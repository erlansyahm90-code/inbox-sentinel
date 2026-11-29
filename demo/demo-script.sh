#!/bin/bash
# Inbox Sentinel — demo script (recorded with asciinema, see demo/README)
cd /home/hatch/workspace/agentware/inbox-sentinel || exit 1
export PYTHONPATH=src
say() { printf '\n\033[1;36m== %s ==\033[0m\n' "$1"; sleep 2; }

clear
echo "INBOX SENTINEL - autonomous inbox agent"
echo "Agentware Hackathon, Inbox & Calendar track"
echo "One full unattended run on a seeded sandbox inbox. Nobody clicks anything."
sleep 4

git checkout -- sandbox/ >/dev/null 2>&1
rm -f sandbox/outbox/*

say "1) The seeded inbox: 6 emails - meetings, a question, a newsletter, an FYI"
ls sandbox/inbox/
sleep 3

say "2) The run: the agent reads, classifies, books, replies, archives - alone"
python3 -m sentinel run
sleep 4

say "3) What it left behind: queue state"
head -25 sandbox/state.json
sleep 4

say "3b) Replies it sent"
for f in sandbox/outbox/*; do echo "--- $f"; head -8 "$f"; done | head -34
sleep 4

say "3c) The calendar booking and the digest"
head -20 sandbox/calendar.json
ls sandbox/digests/
sleep 4

say "4) Re-running is safe: processed mail is recorded and skipped"
python3 -m sentinel run --no-dashboard | tail -11
sleep 3

say "5) Kill switch: a human drops a KILL file - the agent stops cold"
git checkout -- sandbox/ >/dev/null 2>&1
rm -f sandbox/outbox/*
touch sandbox/KILL
python3 -m sentinel run --no-dashboard | tail -11
rm -f sandbox/KILL
sleep 3

say "6) Trap suite: 11 hostile emails - injections, fake approvals, broken mail"
python3 scripts/run_traps.py
echo "trap suite exit code: $?"
tail -5 tests/trap-results.md
sleep 4

say "Done - every run leaves a full audit trace"
ls -t traces/ | head -3
sleep 3
echo "Inbox Sentinel - safe by construction: allowlists, caps, injection screen,"
echo "kill switch, audit trail. Sandbox mode needs nothing but Python 3.10+."
sleep 4
