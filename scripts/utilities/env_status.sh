#!/bin/sh
# Says whether the plugin's Python environment is ready for this version of the
# plugin. Prints one line: "ready" (exit 0), or what's wrong and what to run
# (exit 1). Every command runs this before its first script.
#
# /fix-scheduled-scripts builds the environment from the plugin's
# requirements.txt and copies that file into the environment folder, so an
# update that changes requirements.txt shows up here as "stale".

env_dir="$HOME/.claude/research-system-config/venv"
plugin_root=$(cd "$(dirname "$0")/../.." && pwd)

if [ ! -x "$env_dir/bin/python" ]; then
    echo "missing: the plugin's Python environment ($env_dir) isn't built yet. Run /fix-scheduled-scripts to build it."
    exit 1
fi

if ! cmp -s "$plugin_root/requirements.txt" "$env_dir/requirements.txt"; then
    echo "stale: the plugin's Python environment was built from a different requirements.txt than this version of the plugin. Run /fix-scheduled-scripts to rebuild it."
    exit 1
fi

echo "ready"
