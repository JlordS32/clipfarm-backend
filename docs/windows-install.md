# Windows install

`install.cmd` sets up ClipFarm and Night Studio for one Windows user. `start.cmd` runs them. Neither needs administrator rights, unless Microsoft's Visual C++ runtime is missing. Neither changes your `PATH` or installs a Windows service. To work on the code, follow [the development setup](../README.md#setup-for-development) instead.

## What the installer does

1. Downloads uv 0.13.4, Node.js 24.24.0, FFmpeg 8.1 and PostgreSQL 18.7, and checks each download against a checksum stored in the script. The PostgreSQL files come from the [embedded-postgres](https://www.npmjs.com/package/@embedded-postgres/windows-x64) package.
2. Installs Python 3.12.10 and ClipFarm's locked dependencies.
3. Downloads the matching Night Studio version from GitHub and builds it. The version is a fixed commit in `scripts/windows/install.ps1`, so update it there when Night Studio changes.
4. Creates a database with a random password, and a random token that connects Night Studio to ClipFarm.

It is safe to run again. Tools that are already there are kept, and so are your settings and clips.

## Where things are

Everything except the folder you extracted is in `%LOCALAPPDATA%\ClipFarm`:

| Path | Contents |
|---|---|
| `.env` | Settings, including the database password and API token. Do not share it. The [service setup guide](service-setup.md) lists what you can add |
| `artifacts` | Clips and source recordings |
| `fonts` | Fonts you upload in the layout editor |
| `postgres` | The database |
| `logs` | Database and Night Studio logs |
| `tools`, `venv`, `night-studio` | Programs. The installer can recreate them |
| `work` | Scratch files |

uv keeps Python and its download cache in its own folders, and the speech model goes in your Hugging Face cache on the first clip.

## Start and stop

`start.cmd` starts the database, ClipFarm and Night Studio, then opens the browser. The database listens only on this computer, on port 47329. ClipFarm uses port 8000 and Night Studio uses 4173.

Press Ctrl+C in the window to stop everything. Windows may then ask "Terminate batch job (Y/N)?", and either answer is fine. If you close the window instead, the database and Night Studio can stay in the background until the next `start.cmd` or `install.cmd`, which stops them first.

The sign-in code works once. If you close the whole browser and are asked to sign in again, restart `start.cmd` to get a new code.

## Update

Stop ClipFarm, download and extract the new version, then run its `install.cmd`. Your clips and settings are kept.

## Remove

Stop ClipFarm with Ctrl+C, then delete the folder you extracted and `%LOCALAPPDATA%\ClipFarm`. This deletes your clips and database, so copy out any clips you want first. If you saved Twitch or publishing keys, also remove the `clipfarm` entry in Windows Credential Manager.

## Problems

| Message | What to do |
|---|---|
| Install Microsoft's Visual C++ runtime | Install it from the link shown, then run `install.cmd` again. This one does need administrator rights |
| Another program is using port 8000 | Close the other program. A development copy of ClipFarm also causes this |
| ClipFarm stopped unexpectedly | Read the lines above the message, then run `start.cmd` again |
| Could not download | Check your connection and run `install.cmd` again |
| The database did not start | Read `logs\postgres.log` in `%LOCALAPPDATA%\ClipFarm` |

## How it is checked

The [Windows install workflow](../.github/workflows/windows-install.yml) installs ClipFarm twice on a clean Windows machine, starts it, signs in to Night Studio, checks that a second start does no harm, turns a generated video into a clip and stops everything. It uses a local file, so it does not check downloading from YouTube or Twitch.
