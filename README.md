# zephyr-remote-flash — `west remote` / `zflash`

Build Zephyr applications locally or on a build server, transfer verified
build bundles, flash a devkit attached to either machine, and monitor a local
or server-attached UART from the local terminal.

`zflash` is the standalone entry point. When registered as a west extension,
`west remote` exposes the same subcommands.

## Deployment topologies

### Local build, server flash

```mermaid
flowchart LR
    subgraph Local["Local machine"]
        Build["west build"]
        Bundle["Verified bundle"]
        Terminal["Local VS Code terminal"]
        LocalUART["Local UART monitor (optional)"]
    end

    subgraph Server["Server machine"]
        Install["Verify and atomically install"]
        Flash["JLinkExe / pyocd / blhost"]
        Devkit["Devkit"]
        ServerUART["Server UART (optional)"]
    end

    Build --> Bundle
    Bundle -- "SSH/rsync" --> Install
    Install --> Flash
    Flash --> Devkit
    Devkit --> ServerUART
    ServerUART -- "SSH serial output" --> Terminal
    Devkit -.-> LocalUART
```

Use this when the local machine has the Zephyr toolchain but the debug probe
is attached to the server. The server requires `zflash` and the selected flash
runner. Server UART monitoring additionally requires pyserial on the server.

### Remote build, local flash

```mermaid
flowchart LR
    subgraph Local["Local machine"]
        LocalSource["Local source (optional)"]
        Bundle["Verified bundle"]
        Flash["Local JLinkExe / pyocd / blhost"]
        Devkit["Local devkit"]
        Monitor["Local UART monitor"]
    end

    subgraph Server["Server machine"]
        RemoteSource["Remote application source"]
        Build["Remote west build"]
        Publish["Published bundle"]
    end

    LocalSource -- "SSH/rsync source sync" --> RemoteSource
    RemoteSource --> Build
    Build --> Publish
    Publish -- "SSH/HTTP" --> Bundle
    Bundle --> Flash
    Flash --> Devkit
    Devkit --> Monitor
```

Use this when the server has the build toolchain and the debug probe/UART are
attached locally.

## Install

From this repository:

```bash
python -m pip install -e '.[uart]'
python -m pip install -e '.[dev,uart]'  # development
```

Install `zephyr-remote-flash` on the server for remote publication and for
local-build/server-flash deployment. Install the `uart` extra on every machine
whose UART will be opened.

After installation, check the command and configuration:

```bash
zflash --help
zflash doctor --deep
```

## Optional west registration

This repository is a west extension project. Add it to a workspace manifest:

```yaml
manifest:
  projects:
    - name: zephyr-remote-flash
      url: <repo-url>
      revision: <tag-or-commit>
      west-commands: west-commands.yml
```

Then replace `zflash` with `west remote` in the examples. Standalone `zflash`
does not require a west manifest edit and works outside a west workspace.

## Quick start

Create `zflash.yaml` in the project or
`~/.config/zflash/config.yaml`, then open one reusable SSH session:

```bash
zflash connect
zflash apps
zflash doctor --deep --app gpio_test
```

Dry-run the desired deployment before touching hardware:

```bash
zflash deploy gpio_test --dry-run
zflash sync gpio_test --dry-run
zflash flash latest --dry-run
```

The remote `build` command itself does not have a dry-run mode. Use source
sync, deployment, and flash dry runs to preview those specific operations.

## Configuration

The following example contains both application workflows. The top-level
application fields configure a remote build. `local_build` and `server_flash`
configure the reverse deployment. `flash.board` is the profile used for local
flashing; `server_flash.board` is the profile used by the server.

```yaml
server:
  transport: ssh
  host: build@build-server
  publish_root: .zflash/published
  persist_minutes: 30
  require_session: true

applications:
  gpio_test:
    workspace: zephyrproject
    source_dir: apps/gpio_test
    build_dir: build
    board: zcore_ra8p1_r7ka8p1kflcac_cm85
    local_source_dir: /home/user/zephyrproject/apps/gpio_test
    extra_args: []
    test:
      platform: zcore_ra8p1_r7ka8p1kflcac_cm85
      test_dir: apps/gpio_test
      output_dir: twister-out/gpio_test
      extra_args: []
    local_build:
      workspace: /home/user/zephyrproject
      west: .venv/bin/west
      source_dir: apps/gpio_test
      build_dir: build/gpio_test
      board: zcore_ra8p1_r7ka8p1kflcac_cm85
      extra_args: []
    server_flash:
      board: zcore_ra8p1_cm85
      runner: jlink
      probe: ""
      monitor_location: server
      console:
        port: /dev/ttyACM0
        baud: 115200

flash:
  board: zcore_ra8p1_cm85

console:
  port: /dev/ttyACM1
  baud: 115200

remote_console:
  port: /dev/ttyACM0
  baud: 115200
```

Remote `build_dir` is relative to the remote application source directory.
`local_build.build_dir` is relative to the local workspace. Relative local
workspaces are resolved from the directory where `zflash` runs.

Configuration is layered as defaults, user configuration, project
configuration, environment, then CLI overrides. Supported environment
variables include `ZFLASH_HOST`, `ZFLASH_TRANSPORT`, `ZFLASH_HTTP_URL`, and
`ZFLASH_BOARD`. Unknown dataclass keys and invalid application types are
rejected with explicit errors.

## Local build and server flash

```bash
zflash deploy gpio_test
zflash deploy gpio_test --monitor
zflash deploy gpio_test --monitor --monitor-location local
zflash deploy gpio_test --skip-build
zflash deploy gpio_test --dry-run
```

Deployment performs these steps in order:

1. Check the SSH session and server `zflash` installation.
2. Run local `west build` with structured arguments.
3. Publish the successful local build with per-file SHA-256 metadata.
4. Upload to a unique hidden staging directory under `server.publish_root`.
5. Verify the uploaded manifest, paths, sizes, and hashes on the server.
6. Atomically rename the verified staging directory to its exact build ID.
7. Flash that exact bundle with the configured server runner/profile/probe.
8. Optionally start the configured local or server UART monitor.

A build, upload, verification, installation, or flash failure stops the
sequence. It never substitutes `latest` or an older bundle and never starts
monitoring after a failed flash. `--skip-build` packages the existing configured
build output. `--dry-run` does not build, transfer, install, flash, or monitor.

## Remote build and local flash

```bash
zflash sync gpio_test --dry-run
zflash sync gpio_test
zflash build gpio_test --sync
zflash build gpio_test --sync --flash --monitor
zflash build gpio_test --sync --pristine always
```

Source synchronization uses rsync over the reusable SSH session and excludes
VCS metadata, application build output, Python caches, and `.zflash` data.
Remote deletion is never implicit. It requires both flags and should first be
inspected with a dry run:

```bash
zflash sync gpio_test --delete --dry-run
zflash sync gpio_test --delete --yes
```

A successful remote build publishes and returns an exact build ID. If
publication fails, `build --flash` fails rather than flashing stale output.
Additional application options include `west`, `setup_command`, `pristine`,
`sysbuild`, `cmake_only`, `sync_exclude`, and `extra_args`.

## UART monitoring

```bash
zflash monitor
zflash monitor --port /dev/ttyACM1 --baud 115200
zflash monitor --remote --app gpio_test
zflash monitor --remote --port /dev/ttyACM0 --baud 115200
```

Local monitoring uses `console`. Remote monitoring runs `zflash monitor` on
the server and streams its output over SSH; no serial TCP port is exposed.
Application `server_flash.console` overrides `remote_console`. Set
`server_flash.monitor_location` to `server` or `local` to control monitoring
after `deploy --monitor`.

## SSH sessions

```bash
zflash connect
zflash status
zflash disconnect
```

`connect` opens an OpenSSH ControlMaster. Subsequent commands and rsync reuse
its ControlPath and do not repeatedly prompt for credentials. Authentication
is handled directly by `ssh(1)`, including password, passphrase, and agent
authentication. The session idles out after `server.persist_minutes`.

Keep `server.require_session: true` to fail with a clear “run connect first”
message instead of unexpectedly prompting. Disable it only for deliberately
non-interactive key-based setups.

## Bundle and deployment management

```bash
zflash builds
zflash info latest
zflash info <build-id> --json
zflash fetch <build-id>
zflash verify <build-id>
zflash verify --bundle /path/to/bundle
zflash flash <build-id>
zflash flash --bundle /path/to/bundle
zflash flash --local /path/to/zephyr.hex
zflash reflash --dry-run
```

Published bundles contain a versioned `bundle.json` and declared images with
sizes and SHA-256 hashes. Downloads and server uploads are verified before
use. `flash --bundle` verifies a local/server bundle directory again before
invoking a runner. `flash --local` deliberately flashes a raw file without a
manifest.

`reflash` uses the newest recorded local flash or server deployment, including
its exact build ID, image selection, board, runner, and probe. It does not
select `latest` after a cache miss.

Retention is dry-run first:

```bash
zflash prune --keep 10
zflash prune --remote --keep 10
zflash prune --keep 10 --apply
zflash prune --remote --keep 10 --apply --yes
```

No VS Code cleanup task includes `--apply`.

## Multi-image and multi-core bundles

Create an explicit logical image map when multiple build outputs must be
deployed together:

```bash
zflash publish \
  --build-dir build \
  --name dual_demo \
  --board dual_build_target \
  --flash-board zcore_ra8p1_dual \
  --image cm85=/path/to/cm85/zephyr.elf \
  --image cm33=/path/to/cm33/zephyr.hex \
  --print-build-id
```

Multi-image files are stored under `images/<image-id>/`, avoiding filename
collisions. For `deploy`, declare the map under `local_build`; relative paths
are resolved from the local workspace:

```yaml
local_build:
  image_map:
    cm85: build/dual/cm85/zephyr/zephyr.elf
    cm33: build/dual/cm33/zephyr/zephyr.hex
```

Multi-image bundles require an explicit selection:

```bash
zflash flash --bundle /path/to/bundle --image cm85
zflash flash --bundle /path/to/bundle --all-images
zflash deploy dual_demo --image cm85
zflash deploy dual_demo --all-images
```

Board profiles can define `flash_plan` entries keyed by logical image ID. Each
entry can reference another profile and override runner, probe, device,
address, or other board fields. Flashing follows manifest order and stops on
the first failed image. The built-in `zcore_ra8p1_dual` plan maps `cm85` and
`cm33` to their corresponding single-core profiles.

Legacy single-image/v1 bundles remain readable. Their image ID defaults to the
artifact filename.

## Remote Twister testing

Add a `test` mapping to a remote-build application, then run:

```bash
zflash test gpio_test --dry-run
zflash test gpio_test --sync --build-only --fetch-report
zflash test gpio_test --scenario <scenario-id>
```

The command streams Twister output and preserves its exit status.
`--fetch-report` retrieves `twister.json`, XML reports, and log files into a
timestamped local directory, including after test failures. Hardware device
testing is not enabled implicitly; use build-only mode unless the server has
the required test hardware and Twister configuration.

## VS Code tasks and debugging

The containing Zephyr workspace includes `.vscode/tasks.json`. Tasks invoke
`.venv/bin/zflash` directly, so no shell activation is needed.

1. Run **West Remote: Install / Update** once.
2. Create the real `zflash.yaml` with application paths, server, probe, and
   UART settings.
3. Run **Terminal → Run Task → West Remote: Connect**.
4. Use **Terminal → Run Task** to select a workflow.

The default build task (`Ctrl+Shift+B`) is **Local Build + Server Flash +
Monitor**. The default test task is **Test (Build Only)**. Other tasks cover
both deployment directions, dry-run/no-rebuild deployment, source sync, bundle
inspection/verification, exact reflashing, both UART locations, Twister, and
dry-run pruning.

Task inputs are prompts because standard VS Code tasks cannot dynamically
populate choices from YAML or server results. Use **Applications** and **List
Builds** to discover valid values. Passwords and passphrases are never stored
in task arguments; OpenSSH prompts in the integrated terminal.

For debugging, prepare a stable verified ELF:

```bash
zflash prepare-debug latest --image zephyr.elf --dest .zflash/debug
```

The added **West Remote: J-Link Debug** launch configuration runs this as a
prelaunch task and uses `.zflash/debug/zephyr.elf`. `source.json` records the
exact build ID, image ID, source path, and hash. Set the J-Link device input to
the target being debugged. Existing launch configurations are unchanged.

## Board profiles and runners

Built-in profiles include RA8P1 single-core and dual-core profiles, RW612
blhost, and generic J-Link/pyOCD profiles. Extend them through:

- `~/.config/zflash/boards.d/*.yaml`
- `./zflash.boards.yaml`

Runners are `jlink`, `pyocd`, and `blhost`. J-Link supports serial/IP/tunnel
probe selection. pyOCD supports local UIDs and `remote:<host>:<port>` probe
servers. blhost uses structured arguments and requires confirmation for erase
sequences.

## HTTP bundle service

```bash
zflash serve .zflash/published --bind 127.0.0.1 --port 8765
```

The service serves declared bundle files only and binds loopback by default.
Use SSH forwarding or a trusted VPN. It has no built-in authentication or TLS;
do not expose it directly to untrusted networks. SHA-256 detects corruption
but does not authenticate the publisher.

## Platform support and development

Linux is the primary validated platform for SSH multiplexing, serial
monitoring, and probe tooling. Pure-Python bundle operations are portable.
Run development checks with:

```bash
python -m pytest tests -q
black --check src commands tests
python -m build --wheel
```

## License

Apache-2.0
