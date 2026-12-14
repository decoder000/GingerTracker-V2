# GingerTracker V2

A fast, minimalist Windows telemetry & map-submission tracker for Ginger GIS sessions.

## Features
- **Live Session Overlay**: Floating always-on-top HUD tracking active Ginger IDs, roles (`Checker`, `Labeler`, `Filterer`, `Reviewer`, `Judger`), active working time, shift duration with pause/resume, and verified map submissions.
- **Analytics Dashboard**: Tabbed single-page dashboard (**Overview**, **Projects**, **Cutoff**, **History**) with bi-monthly PHT cutoff analytics, role benchmarks, 50-row paginated audit ledger, debounced search/status/role filters, and CSV export.
- **Pure Dark & Pure Light Themes**: Instant 1-click theme toggle persisted locally, with 4x supersampled anti-aliased icons and Windows 11 typography (`Segoe UI Variable` + `Cascadia Mono`).
- **Optimized Performance**: Zero-pop-in cold start, coalesced 120Hz pure-Tkinter dragging, virtualized Canvas tables with O(1) hover highlights, background daemon polling with dirty-guarded persistence, and zero external network calls.

## Installation

### Option 1: Windows Installer (Recommended)
Run `release\GingerTracker-V2-Setup.exe` to install **GingerTracker V2** with Start Menu integration, an optional Desktop shortcut, and a clean uninstaller.

### Option 2: Portable Executable
Run `release\GingerTracker-V2-Portable.exe` directly from any folder. Local data and settings are stored next to the executable in `GingerTracker_data\`.

## Building from Source

Install dependencies:
```powershell
pip install -r requirements.txt
```

Build the standalone portable executable:
```powershell
pyinstaller --noconfirm --onefile --windowed --optimize 2 --name GingerTracker-V2-Portable --distpath E:\GingerTracker-V2\release --workpath E:\GingerTracker-V2\build --specpath E:\GingerTracker-V2\build --icon E:\GingerTracker-V2\assets\app_icon.ico --add-data "E:\GingerTracker-V2\assets\app_icon.ico;." --exclude-module matplotlib --exclude-module numpy --exclude-module pandas --exclude-module scipy --exclude-module unittest --exclude-module pydoc --paths E:\GingerTracker-V2\src E:\GingerTracker-V2\src\ginger_counter.py
```

Compile the Windows installer (requires [Inno Setup 6](https://jrsoftware.org/isinfo.php)):
```powershell
"C:\Program Files (x86)\Inno Setup 6\ISCC.exe" E:\GingerTracker-V2\installer\GingerTracker-V2.iss
```
