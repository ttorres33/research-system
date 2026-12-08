---
name: fix-scheduled-scripts
description: Point the scheduled scripts at the current plugin version and its Python environment - updates the stable symlink, builds or rebuilds the plugin's Python environment, and moves crontab entries onto both. Run after every plugin update
allowed-tools: [Bash]
---

# Fix Scheduled Scripts Command

Run this after every plugin update, and whenever a command says the plugin's Python environment is missing or stale. This command:
1. Creates or updates a stable symlink pointing to the current plugin location
2. Builds or rebuilds the plugin's Python environment, `~/.claude/research-system-config/venv`, from this version's `requirements.txt`, after showing the commands and asking
3. Moves research-system crontab entries onto the symlink path and the environment's `python`, after showing the change and asking

The symlink and the environment both live in `~/.claude/research-system-config/`, outside the plugin folder, because every plugin update installs into a new folder.

## Step 1: Create/Update Stable Symlink

1. **Define paths:**
   - Symlink location: `~/.claude/research-system-config/plugin` (stable, never changes)
   - Target: `${CLAUDE_PLUGIN_ROOT}` (actual plugin location, may change)

2. **Check config directory:**
   - Run: `test -d ~/.claude/research-system-config && echo "EXISTS" || echo "NOT_FOUND"`
   - If NOT_FOUND: Run `mkdir -p ~/.claude/research-system-config`
   - If EXISTS: Continue (directory already exists)

3. **Check if symlink exists:**
   - Run: `ls -la ~/.claude/research-system-config/plugin 2>/dev/null || echo "NOT_FOUND"`

4. **Handle existing path:**
   - If symlink exists and points to correct location: "Symlink already up to date"
   - If symlink exists but points to wrong location: Remove and recreate
   - If regular directory exists: Show error - "Cannot create symlink: ~/.claude/research-system-config/plugin exists as a directory. Please remove or rename it."
   - If not found: Create new symlink

5. **Create/update symlink:**
   - Run: `ln -sfn "${CLAUDE_PLUGIN_ROOT}" ~/.claude/research-system-config/plugin`
   - Verify: `ls -la ~/.claude/research-system-config/plugin`
   - Report: "Created symlink: ~/.claude/research-system-config/plugin -> [actual path]"

## Step 2: The Plugin's Python Environment

The plugin's commands and scheduled scripts run with `~/.claude/research-system-config/venv/bin/python`, never with whatever `python3` is on the PATH. The environment is built from the plugin's `requirements.txt`, a lockfile with a checksum for every package, and keeps a copy of that file so the plugin can tell when an update needs a rebuild.

1. **Check it:**
   ```bash
   sh "${CLAUDE_PLUGIN_ROOT}/scripts/utilities/env_status.sh"
   ```
   - `ready`: report "Environment up to date" and go to Step 3. Exception: if the user is here because a script failed with `ModuleNotFoundError`, or the environment is otherwise broken, go on and offer the rebuild anyway
   - `missing` or `stale`: go on

2. **Check for uv:** run `uv --version`.
   - If uv isn't installed: tell the user the plugin needs uv to build its environment, give them https://docs.astral.sh/uv/getting-started/installation/, and stop here. Report the symlink's result, and say the environment and the crontab entries wait until uv is installed and this command runs again.

3. **Show the commands and ask.** Show these, say what they do, and ask "Build the plugin's Python environment now? (yes/no)":
   ```bash
   mkdir -p ~/.claude/research-system-config
   uv venv --clear ~/.claude/research-system-config/venv --python 3.13 --managed-python
   uv pip install --python ~/.claude/research-system-config/venv/bin/python --require-hashes --only-binary :all: -r "${CLAUDE_PLUGIN_ROOT}/requirements.txt"
   cp "${CLAUDE_PLUGIN_ROOT}/requirements.txt" ~/.claude/research-system-config/venv/requirements.txt
   ```
   - `uv venv --clear` replaces any old environment, so a package that a new `requirements.txt` drops doesn't stay behind. `--managed-python` uses a Python that uv installed; uv downloads Python 3.13 if it has none of its own
   - `uv pip install --require-hashes --only-binary :all:` installs exactly the versions in `requirements.txt`, checks every download against its checksum, and refuses anything that would have to be built from source
   - `cp` records which `requirements.txt` the environment was built from

4. **On yes:** run them one at a time, then check again with `env_status.sh`: it must print `ready`.
   - On any failure: show uv's error and stop without the `cp`, so the check keeps reporting the environment as not ready. If the `uv venv` step had succeeded, say plainly that the old environment is gone (`--clear` removed it), so cron jobs that use it fail every night until a rebuild works. Either way, running this command again retries it.

5. **On no:** say that the plugin's commands, and any cron job already moved onto the environment, won't run until it's built, and stop. Report the symlink's result.

## Step 3: Check the Crontab

Only research-system entries change: lines that mention `research-system` and run `fetch_papers.py` or `monitor_sources.py`. Each one gets:
- **The stable folder:** any `cd <path>/scripts/automation` becomes `cd ~/.claude/research-system-config/plugin/scripts/automation`. This covers old locations such as `~/.claude/plugins/cache/research-system/`, `~/.claude/plugins/research-system/`, or any absolute path
- **The environment's interpreter:** the word before the script name becomes `~/.claude/research-system-config/venv/bin/python`

The work happens in files in `~/.claude/research-system-config/` that only the user can read, never through `echo`, which would pass every other job's line through shell quoting.

1. **Save the current crontab** to a working file:
   ```bash
   umask 077; crontab -l > ~/.claude/research-system-config/crontab.current
   ```
   If `crontab -l` exits non-zero, or the file is empty, there is no crontab to fix: remove `crontab.current`, say so, and go to Step 5. A failed read must never be installed as an empty crontab.

2. **Write the corrected copy:**
   ```bash
   umask 077; sed -E \
     -e '/research-system/ s#cd [^ ]+/scripts/automation &&#cd ~/.claude/research-system-config/plugin/scripts/automation \&\&#' \
     -e '/research-system/ s#&& [^ ]+ (fetch_papers|monitor_sources)\.py#\&\& ~/.claude/research-system-config/venv/bin/python \1.py#' \
     ~/.claude/research-system-config/crontab.current > ~/.claude/research-system-config/crontab.new
   ```

3. **Find lines it couldn't move** (fully or partly):
   ```bash
   grep -E 'fetch_papers\.py|monitor_sources\.py' ~/.claude/research-system-config/crontab.new | grep research-system | grep -v -E 'cd ~/\.claude/research-system-config/plugin/scripts/automation && ~/\.claude/research-system-config/venv/bin/python [a-z_]+\.py'
   ```
   Show any line this prints as needing a hand edit, saying which part is still old: the folder (a quoted path, say), the interpreter (one that starts the script through `/usr/bin/env`, say), or both.

4. **Compare:**
   ```bash
   diff ~/.claude/research-system-config/crontab.current ~/.claude/research-system-config/crontab.new
   ```
   - No difference: say the crontab entries are already right, remove `crontab.current` and `crontab.new`, and go to Step 5
   - Otherwise: show the diff, and check that `wc -l` gives the same line count for both files. If it doesn't, stop and remove both

   Example of a changed line:
   - Before: `0 6 * * * cd ~/.claude/plugins/cache/research-system/scripts/automation && /usr/bin/python3 fetch_papers.py`
   - After: `0 6 * * * cd ~/.claude/research-system-config/plugin/scripts/automation && ~/.claude/research-system-config/venv/bin/python fetch_papers.py`

## Step 4: Update the Crontab

1. Ask: "Apply these changes to your crontab? (yes/no)"
2. **On yes:**
   1. Check that nothing changed the crontab meanwhile:
      ```bash
      crontab -l | diff -q - ~/.claude/research-system-config/crontab.current
      ```
      If it reports a difference, something changed the crontab while the user was deciding: stop without installing, remove `crontab.current` and `crontab.new`, and ask the user to run this command again.
   2. Install: `crontab ~/.claude/research-system-config/crontab.new`
   3. Verify: `crontab -l | grep -E 'fetch_papers|monitor_sources'`. Each research-system line shows `~/.claude/research-system-config/venv/bin/python`
   4. Keep the crontab from before the change, replacing any older copy, and remove the new file:
      ```bash
      mv ~/.claude/research-system-config/crontab.current ~/.claude/research-system-config/crontab.before-fix
      rm ~/.claude/research-system-config/crontab.new
      ```
      Tell the user `crontab.before-fix` is their crontab from before this change, in case they want it back (`crontab ~/.claude/research-system-config/crontab.before-fix`). A later run that changes nothing leaves it alone.
3. **On no:** remove `crontab.current` and `crontab.new`.

## Step 5: Report Results

**Provide summary:**

```
Fix Scheduled Scripts Complete

Symlink Status:
- ~/.claude/research-system-config/plugin -> [actual plugin path]
- Status: [Created/Updated/Already correct]

Python Environment:
- ~/.claude/research-system-config/venv
- Status: [Up to date/Built/Rebuilt/Not built: reason]

Crontab Updates:
- Entries updated: [N]
- [List each updated entry if any]
- Needing a hand edit: [lines from Step 3, if any]
- Previous crontab saved at: ~/.claude/research-system-config/crontab.before-fix [if a change was installed]

Scheduled Scripts:
- fetch_papers.py: [Found at HH:MM daily / Not scheduled]
- monitor_sources.py: [Found at HH:MM daily / Not scheduled]
```

**If no crontab exists:**
```
Fix Scheduled Scripts Complete

Symlink Status:
- ~/.claude/research-system-config/plugin -> [actual plugin path]
- Status: Created

Python Environment:
- Status: [Up to date/Built/Rebuilt/Not built: reason]

Crontab Updates:
- No crontab found. Run /setup-research-automation to configure scheduled scripts.
```

## Error Handling

- **Cannot create symlink directory:** Check ~/.claude/research-system-config/ exists and is writable
- **uv not installed:** Give the user uv's installation page, https://docs.astral.sh/uv/getting-started/installation/, and stop before the environment and crontab steps
- **Environment build failed:** Show uv's error. The old environment is gone, so the scheduled scripts fail until a rebuild works; running this command again retries it
- **Crontab permission denied:** Show error, suggest checking user permissions
- **Symlink target doesn't exist:** Show error - plugin may not be properly installed
- **Cannot read ${CLAUDE_PLUGIN_ROOT}:** Show error - Claude Code environment variable not available

## When to Run This Command

Run this command:
- After every plugin update: the new version installs into a new folder, and may need a rebuilt environment
- When a plugin command says the plugin's Python environment is missing or stale
- When scheduled scripts stop working after a Claude Code update
- When cron logs show errors about missing plugin scripts
- When a log shows `venv/bin/python: No such file or directory` or `ModuleNotFoundError`
- After reinstalling the research-system plugin

## Notes

- This command is safe to run multiple times - it's idempotent
- The symlink and the Python environment both live in ~/.claude/research-system-config/, alongside config.yaml, so plugin updates don't remove them
- Building the environment is an install, so this command always shows the commands and asks first; it never builds the environment on its own
- The crontab is changed only after showing the diff and asking, and the previous crontab is kept in ~/.claude/research-system-config/crontab.before-fix
