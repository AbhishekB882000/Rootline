# Installing Rootline on a test PC

For engineers setting up a PC that runs tests. **Only records? You need nothing installed:** open the hosted portal's URL and sign in with your work email.

A PC that runs the test tools needs the Rootline Agent. You need Windows 10 or 11, Chrome or Edge, and internet access for the first run. No admin rights.

1. **Download `Rootline-Setup-<version>.exe`** from the project's GitHub Releases page (or the **Install the Rootline Agent** link in the portal), and run it. If Windows shows "Windows protected your PC", click **More info** → **Run anyway** (the installer is not code-signed yet).
2. **Click through the installer.** It installs into `%LOCALAPPDATA%\Programs\Rootline` for your Windows user only, and installs Python 3.12 for you if it is missing. Leave **Start the Rootline Agent when I sign in** ticked. At the end it starts the agent (a minimised **Rootline Agent** window) and opens the portal.
3. **Sign in** to the portal with your work email (Cloudflare Access sends a code by email, or uses your company login).
4. **Connect this PC:** on the **Tools** page (or the user menu), click **Connect this PC** and type the 6-digit code shown in the Rootline Agent window (click it on the taskbar). If the browser asks to allow access to devices on your local network, click **Allow**. The page then shows "Connected to <PC name> · agent vX.Y.Z".
5. **Choose your data folder** in Settings → Data folder → **Change…**. Use a folder on a drive that stays connected, for example `D:\RootlineData`. The tools' results and logs and the audit log go there. The first Windows user to connect on this PC is its admin; only an admin can set the data folder.
6. **If this PC kept records before** (an older Rootline, or the offline portal): user menu → **Copy records from this PC…**. They are merged into the shared records: matched by id, the newer one kept, nothing deleted. Records saved in the browser before 1.0 are offered for copying when the portal first loads.

**Without the installer** (IT rules, or a portable copy): download `Rootline_vX.Y.Z.zip` from the same release, unzip it anywhere you can write (not `C:\Program Files`), install [Python 3.12](https://www.python.org/downloads/) (tick **Add python.exe to PATH**), then run `agent\Rootline-Agent.bat` (add `--install-autostart` to start it at sign-in). `Rootline.bat` also starts the offline portal on `http://localhost:5173`, which keeps its own records on this PC.

**Old tool folders are not moved.** Results, logs and sessions from earlier zips (`logs`, `Results`, `sessions` and so on inside the old tool folders) stay where they were. Copy anything you need into your data folder, then delete the old copy.

## Check it works

Go to **Test Automation** and click **Launch** on a tool you have hardware for. The tool opens on this PC and shows as Running in the portal. **Stop** closes it. New results appear under your data folder, in `<tool>\<year-month>\` folders named `<TOOL>_<device>_<date>_<start time>_<UTC offset>`.

## If something goes wrong

See **Troubleshooting** in the [README](../README.md#troubleshooting). The most common one: "The Rootline Agent is not running on this PC". Click **Start agent** in the portal (allow "Open Rootline Agent?" the first time), or start **Rootline Agent** from the Start menu and click **Retry**. "Read-only: ... not signed in": reload the page and sign in again.

## Updating

Run the new `Rootline-Setup-<version>.exe`: it stops the agent, replaces the files and starts it again. Your settings (`%APPDATA%\Rootline`), your data folder and the shared records are not touched. When the portal shows "Update needed", the agent on this PC is older than the portal needs, and updating this way fixes it.

## Uninstalling

Settings → Apps → **Rootline Agent** → Uninstall. It stops the agent, removes the sign-in start and the tools' Python environments. Your settings (`%APPDATA%\Rootline`), your data folder and Python 3.12 stay.
