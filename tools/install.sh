#!/usr/bin/env bash
# Install the scripts of bin/ into ~/.local/bin, keeping each file it replaces as
# <name>.bak-<date>.
#
# usage: tools/install.sh [-n] [-f]
#   -n  show what would change (a diff per file) and change nothing
#   -f  install even with uncommitted changes to the scripts
#
# Bash reads a script while it runs it, and an update takes a minute or more. So no file is
# rewritten in place: the new copy is written beside the old one and renamed over it, and a
# run that is under way keeps the old file.
set -euo pipefail

usage() {
	sed -n '5,7s/^# \{0,1\}//p' "$0" >&2
	exit 2
}
dry=0 force=0
while getopts nf opt; do
	case $opt in
	n) dry=1 ;;
	f) force=1 ;;
	*) usage ;;
	esac
done
[ "$OPTIND" -gt "$#" ] || usage

cd "$(dirname "${BASH_SOURCE[0]}")/.."
dest=$HOME/.local/bin # where the unit of the update check looks for it
scripts=(bin/*)

# Install what a commit holds, so that the installed copies can be traced back to it. A
# download without .git has no commit to name
from="from a download"
if [ -e .git ]; then
	dirty=$(git status --porcelain -- bin)
	if [ -n "$dirty" ] && [ "$force" = 0 ]; then
		printf 'install.sh: uncommitted changes:\n%s\ncommit them first, or use -f\n' "$dirty" >&2
		exit 1
	fi
	from="$(git log -1 --format='%h of %cs')${dirty:+ + uncommitted changes}"
fi

# All or nothing: one script may need the other's new version
for script in "${scripts[@]}"; do bash -n "$script"; done

if [ ! -d "$dest" ]; then
	if [ "$dry" = 1 ]; then echo "would create $dest"; else mkdir -p "$dest"; fi
fi
for script in "${scripts[@]}"; do
	name=${script##*/}
	target=$dest/$name
	if [ -f "$target" ] && [ -x "$target" ] && cmp -s "$script" "$target"; then
		echo "$name: already installed"
		continue
	fi
	backup=''
	if [ -f "$target" ]; then
		backup=$target.bak-$(date +%F)
		[ ! -e "$backup" ] || backup+=$(date +-%H%M%S)
	fi
	if [ "$dry" = 1 ]; then
		echo "$name: would install $from${backup:+, keeping the old one as ${backup##*/}}"
		[ -z "$backup" ] || diff -u "$target" "$script" || true
		continue
	fi
	# On PATH, an old copy must not look like one more command
	if [ -n "$backup" ]; then cp -p "$target" "$backup" && chmod a-x "$backup"; fi
	new=$(mktemp "$dest/.$name.XXXXXX")
	cp "$script" "$new"
	chmod 755 "$new"
	mv -f "$new" "$target"
	echo "$name: installed $from${backup:+, old one kept as ${backup##*/}}"
done

case :$PATH: in
*:"$dest":*) ;;
*) echo "note: $dest is not on PATH, so the shell does not find the scripts by name" >&2 ;;
esac
systemctl --user is-enabled --quiet otel-lgtm-update-check.timer 2>/dev/null ||
	echo "note: no otel-lgtm-update-check.timer is enabled, so nothing looks for new releases" >&2
