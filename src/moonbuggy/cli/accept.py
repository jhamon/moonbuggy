"""The accept subcommand and ledger helpers."""

import argparse
import sys
from pathlib import Path

from ..accepted import (
    Acceptance,
    Entry,
    entry_for,
    is_git_ignored,
)
from ..accepted import load as load_accepted
from ..accepted import save as save_accepted
from ..report import (
    FINDING_STATUSES,
    find_record,
    read_jsonl,
)
from .common import _accept_path, _display_path


def _accept(args: argparse.Namespace) -> int:
    """Add to, list, or remove from the accepted-equivalents ledger.

    Args:
        args: the parsed `moonbuggy accept` command line.

    Returns:
        The process exit code: 0 on success, 2 for anything the user has to
        fix -- an id no run produced, an entry that is not there.
    """
    project_dir = Path(args.project).resolve()
    path = _accept_path(args, project_dir)
    entries = list(load_accepted(path))

    if args.list:
        return _accept_list(entries, _display_path(path, project_dir))
    # Duplicates collapse silently: the same id twice is one decision, and the
    # ledger forbids two entries for one id anyway.
    ids = list(dict.fromkeys(args.mutant_ids))
    if args.from_stdin:
        # One id per line is the contract (jq -r prints exactly that), but
        # splitting on any whitespace keeps a paste of `--list`-style output
        # from turning into an error for no reason. Empty lines are skipped:
        # `grep` that matched nothing must not look like a crash.
        piped = sys.stdin.read().split()
        ids = list(dict.fromkeys([*ids, *piped]))
    if not ids:
        print(
            "moonbuggy: accept needs a mutant id (or --list, or --from-stdin). "
            "Ids are the `id=...` token on each result line.",
            file=sys.stderr,
        )
        return 2
    if args.remove:
        return _accept_remove(entries, ids, path, project_dir)
    if not args.reason:
        print(
            "moonbuggy: accept needs --reason. An acceptance without one is a "
            "claim nobody can check and nobody will revisit.",
            file=sys.stderr,
        )
        return 2
    return _accept_add(entries, ids, args, path, project_dir)


def _accept_list(entries: list[Entry], path: str) -> int:
    # One line per entry, `id` first and key=value after it, so the ledger
    # greps the same way results.txt does.
    if not entries:
        print(f"moonbuggy: no accepted mutants in {path}", file=sys.stderr)
        return 0
    for entry in entries:
        print(
            f"{entry.id}  operator={entry.operator}  "
            f"accepted_at={entry.accepted_at}  "
            f"reason={entry.reason}"
        )
    return 0


def _accept_remove(
    entries: list[Entry], ids: list[str], path: Path, project_dir: Path
) -> int:
    removed = [entry for entry in entries if entry.id in ids]
    missing = [mid for mid in ids if mid not in {e.id for e in entries}]
    if not removed:
        print(
            f"moonbuggy: no entry for {missing[0]} in "
            f"{_display_path(path, project_dir)}",
            file=sys.stderr,
        )
        return 2
    save_accepted(path, [entry for entry in entries if entry.id not in ids])
    for entry in removed:
        print(
            f"moonbuggy: removed {entry.id} from {_display_path(path, project_dir)}. "
            "It is reported as a finding again from the next run.",
            file=sys.stderr,
        )
    if missing:
        print(
            f"moonbuggy: no entry for {', '.join(missing)} in "
            f"{_display_path(path, project_dir)}",
            file=sys.stderr,
        )
        return 2
    return 0


def _accept_add(
    entries: list[Entry],
    ids: list[str],
    args: argparse.Namespace,
    path: Path,
    project_dir: Path,
) -> int:
    # The mutation's text comes from the last run's records rather than from
    # re-generating mutants: it is the run the human just read, and it is what
    # the fingerprint has to be taken from for the acceptance to mean "this
    # mutation, as reviewed".
    results = project_dir / args.output_dir / "results.jsonl"
    if not results.exists():
        print(
            f"moonbuggy: no results at {_display_path(results, project_dir)}. "
            "Run moonbuggy first -- an acceptance records a decision about a "
            "mutant a run produced.",
            file=sys.stderr,
        )
        return 2
    # Everything is looked up before anything is written, so a bulk acceptance
    # is all-or-nothing: a typo in one id of twenty must not leave a ledger
    # with nineteen entries the caller believes is twenty.
    records = []
    missing = []
    for mutant_id in ids:
        record = find_record(read_jsonl(results), mutant_id)
        if record is None:
            missing.append(mutant_id)
        else:
            records.append(record)
    if missing:
        suffix = "" if len(missing) == 1 else "s"
        print(
            f"moonbuggy: no mutant with id{suffix} {', '.join(missing)} in "
            f"{_display_path(results, project_dir)}",
            file=sys.stderr,
        )
        return 2

    new_entries = [
        entry_for(
            record["id"],
            record["file"],
            record["operator"],
            record["original"],
            record["mutated"],
            reason=args.reason,
        )
        for record in records
    ]
    existed = path.exists()
    replaced_ids = {e.id for e in entries} & {e.id for e in new_entries}
    kept = [e for e in entries if e.id not in {n.id for n in new_entries}]
    save_accepted(path, [*kept, *new_entries])

    display = _display_path(path, project_dir)
    if len(new_entries) == 1:
        entry = new_entries[0]
        verb = "updated" if entry.id in replaced_ids else "accepted"
        print(
            f"moonbuggy: {verb} {entry.id} in {display}. "
            "It still runs and is still reported; it is counted separately.",
            file=sys.stderr,
        )
    else:
        updated = len(replaced_ids)
        print(
            f"moonbuggy: accepted {len(new_entries)} mutants in {display} "
            f"({updated} updated, {len(new_entries) - updated} new). "
            "They still run and are still reported; they are counted separately.",
            file=sys.stderr,
        )
    for record in records:
        if record["status"] not in FINDING_STATUSES:
            # Accepting a killed mutant is not an error -- the ledger is about
            # the mutation, and a test may stop killing it tomorrow -- but
            # silence here would let someone believe they had explained away a
            # finding they had not. A bulk acceptance selects by pattern, so it
            # is the likeliest way to sweep in a mutant that was not a finding.
            print(
                f"moonbuggy: note -- {record['id']} was {record['status']} in "
                "that run, so the acceptance does nothing until it survives.",
                file=sys.stderr,
            )
    if not existed and is_git_ignored(path):
        print(
            f"moonbuggy: warning -- git ignores {display}, "
            "so this decision will not be committed and the next clone will "
            "not have it. The ledger is meant to be in version control: in "
            ".gitignore, replace `.moonbuggy/` with `.moonbuggy/*` followed by "
            "`!.moonbuggy/accepted.toml`.",
            file=sys.stderr,
        )
    return 0


def _has_ledger(acceptance: Acceptance) -> bool:
    # "Is there anything to say about the ledger?" -- false for the
    # overwhelmingly common case of a project that has never accepted
    # anything, which must not gain a line of output for a file it does not
    # have.
    return bool(
        acceptance.accepted
        or acceptance.stale
        or acceptance.ambiguous
        or acceptance.orphaned
        or acceptance.relocated
    )


def _ledger_line(acceptance: Acceptance) -> str:
    # The agent format's second summary line: key=value, like every other line
    # a parser reads, and printed only when a ledger exists.
    summary = acceptance.summary()
    return "moonbuggy: " + "  ".join(
        [
            f"accepted={summary['accepted']}",
            f"unexplained={summary['unexplained']}",
            f"stale={summary['stale']}",
            f"-> {acceptance.path}",
        ]
    )


def _ledger_warnings(acceptance: Acceptance) -> list[str]:
    """Everything about the ledger that needs saying out loud.

    Stale and ambiguous acceptances are printed in both report formats and
    under `--quiet`, because both mean a mutant is being reported that somebody
    believes they already dealt with. That is exactly the surprise a run must
    not keep to itself.

    Args:
        acceptance: the run's ledger outcome.

    Returns:
        Zero or more lines for stderr.
    """
    lines = []
    for entry in acceptance.stale:
        lines.append(
            f"moonbuggy: the acceptance for {entry.id} is stale -- that line "
            "has changed since it was accepted, so it is reported as "
            "unexplained. Re-review it and `moonbuggy accept` it again if it "
            "is still equivalent."
        )
    for entry in acceptance.ambiguous:
        lines.append(
            f"moonbuggy: the acceptance for {entry.id} matches more than one "
            f"mutant in {entry.file}, so it was not applied to any of them. "
            "Accept the mutant you mean by its current id."
        )
    return lines
