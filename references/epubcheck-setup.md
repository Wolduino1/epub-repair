# EPUBCheck setup across macOS, Windows, and Linux

EPUBCheck is the official EPUB validator. It is a Java tool, so there are two
independent questions:

1. Is a Java runtime available?
2. Is an EPUBCheck executable/jar available?

`setup_epubcheck.py` answers both and prints commands for the current machine.
It never assumes Homebrew and never installs without confirmation.

## Detection only

```bash
python3 setup_epubcheck.py --check
python3 setup_epubcheck.py --check --probe   # also probe package availability
python3 setup_epubcheck.py --check --json
```

The plan includes:

- OS and version (`platform.system()` / `platform.platform()`);
- Linux distribution from `/etc/os-release`;
- Java path/version, or “not found”;
- an existing EPUBCheck from `PATH`, `EPUBCHECK_JAR`, or user-local installs;
- available package managers.

## Guided install

```bash
python3 setup_epubcheck.py --install --dry-run   # print commands only
python3 setup_epubcheck.py --install             # show commands, ask y/N, run
python3 setup_epubcheck.py --install --yes       # skip the prompt (scripted use)
python3 setup_epubcheck.py --install --portable  # skip package managers
```

The script prefers a native package when one is actually available, then falls
back to the official portable release.

### macOS

| Situation | Command |
|---|---|
| Homebrew present | `brew install epubcheck` |
| No Homebrew | Install Homebrew, or use the portable fallback |
| Java missing + Homebrew | `brew install openjdk` |

The Homebrew formula pulls a Java dependency. If the user does not want
Homebrew, the portable fallback downloads the official EPUBCheck zip and needs a
separate Temurin/OpenJDK installation.

### Windows

| Situation | Command |
|---|---|
| Chocolatey present | `choco install epubcheck -y` |
| Scoop present | `scoop install epubcheck` |
| Neither, but winget present | `winget install --id EclipseAdoptium.Temurin.21.JDK -e`, then portable EPUBCheck |
| No package manager | Install Temurin/OpenJDK manually, then portable EPUBCheck |

The portable install goes to `%LOCALAPPDATA%\epubcheck\<version>\`. The runner
searches that tree for `epubcheck.jar`; no PATH change is required for the skill.
For command-line use outside the skill, set `EPUBCHECK_JAR`.

Package names in third-party managers can change. `--probe` checks before the
script offers an install; if the probe fails, it uses the portable path.

### Linux

| Distribution family | Package command |
|---|---|
| Debian/Ubuntu (apt) | `sudo apt-get install -y epubcheck` |
| Fedora/RHEL (dnf) | `sudo dnf install -y epubcheck` |
| Arch (pacman) | `sudo pacman -S --noconfirm epubcheck` |
| openSUSE (zypper) | `sudo zypper --non-interactive install epubcheck` |
| Alpine (apk) | `sudo apk add epubcheck` |

If the distribution does not package EPUBCheck, install a headless JRE
(`default-jre-headless`, `java-21-openjdk-headless`,
`jre-openjdk-headless`, …) and use the portable fallback, which installs to
`~/.local/share/epubcheck/<version>/`.

The script checks the package index first (`apt-cache show`, `dnf info`,
`pacman -Si`, `zypper info`, `apk info -e`). A package existing in one release
does not guarantee it exists in another; the fallback covers that.

## Portable fallback

The script reads the latest release from:

```
https://api.github.com/repos/w3c/epubcheck/releases/latest
```

It selects the `.zip` asset, downloads it, extracts it with zip-slip protection,
and looks for `epubcheck.jar`. The download is user-local; no system directories
are modified. If GitHub is unreachable, the script prints the releases page:

```
https://github.com/w3c/epubcheck/releases
```

## After installation

`epubcheck_runner.py` detects:

- `epubcheck` on `PATH`;
- `EPUBCHECK_JAR`;
- `/opt/homebrew/bin/epubcheck`, `/usr/local/bin/epubcheck`;
- `~/.local/bin/epubcheck`;
- `~/.local/share/epubcheck/**/epubcheck.jar`;
- `%LOCALAPPDATA%\epubcheck\**\epubcheck.jar`.

Verify with:

```bash
python3 validate_epub.py fixed.epub --epubcheck auto
```

If it still reports “未运行”, set `EPUBCHECK_JAR` explicitly or pass the jar:

```bash
python3 validate_epub.py fixed.epub --epubcheck /path/to/epubcheck.jar
```

## Safety notes

- `--install` shows the exact command and asks before running it.
- `--dry-run` never downloads or executes.
- `sudo` commands are printed; the shell may ask for a password.
- The portable download is from the official `w3c/epubcheck` GitHub releases.
- The script does not modify `PATH` or system-wide configuration.
- For managed/corporate machines, prefer `--check` and let the user or IT run
  the command.
