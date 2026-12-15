# Installing Rootline on a test PC

For engineers setting up Rootline on a bench PC. About 10 minutes, plus a few minutes the first time each tool starts.

You need Windows 10 or 11, Chrome or Edge, and internet access for the first run. No admin rights.

1. **Install Python 3.12** from [python.org](https://www.python.org/downloads/). In the installer, tick **Add python.exe to PATH**. You don't need Node.js: it is in the zip.
2. **Download `Rootline_vX.Y.Z.zip`** from the project's GitHub Releases page. Unzip it anywhere you can write, for example `D:\Rootline`. Not `C:\Program Files`.
3. **Double-click `Rootline.bat`** in the unzipped folder. The Rootline Agent window opens first, then the local portal in your browser (`http://localhost:5173`). Keep the agent window open while you work.
4. **Choose your data folder** when the portal asks ("Set the data folder before running any test."). Use a folder on a drive that stays connected, for example `D:\RootlineData`. A network share works but is slower. Results, logs, portal records and the audit log all go there. The first Windows user to connect on this PC becomes its Rootline admin; only an admin can set the data folder.
5. **To use the hosted portal:** open the hosted URL, log in with your company account, click **Connect this PC**, and type the 6-digit code shown in the agent window. If the browser asks to allow access to devices on your local network, click **Allow**. The top bar then shows "Connected to <PC name> · agent vX.Y.Z".
6. **If you used Rootline before:** when the portal shows "Records found in this browser", click **Copy** (or **Merge** if this PC already has records). Do this in each browser and at each address you used before (`localhost` and the hosted URL). The browser copy is kept aside, never deleted.
7. **Old tool folders are not moved.** Results, logs and sessions from earlier zips (`logs`, `Results`, `sessions` and so on inside the old tool folders) stay where they were. Copy anything you need into your data folder, then delete the old unzipped copy.

## Check it works

Go to **Test Automation** and click **Launch** on a tool you have hardware for. The tool opens on this PC and shows as Running in the portal. **Stop** closes it. New results appear under your data folder, in `<tool>\<year-month>\` folders named `<TOOL>_<device>_<date>_<start time>_<UTC offset>`.

## If something goes wrong

See **Troubleshooting** in the [README](../README.md#troubleshooting). The most common one: "Rootline agent not running on this PC". Start `agent\Rootline-Agent.bat` (or `Rootline.bat`) and click **Retry**.

## Updating

Download the new zip and unzip it next to the old one, then run the new `Rootline.bat`. Your settings (`%APPDATA%\Rootline`) and your data folder are not inside the zip, so they carry over. Delete the old folder once the new one works. When the portal shows "Update needed", the agent on this PC is older than the portal needs, and updating this way fixes it.
