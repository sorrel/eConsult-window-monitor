"""Unified `econsult` command-line interface.

Matches the sibling tools' idiom (Click + a ColouredGroup). The daemon itself
stays standard-library-only; Click is used only for this presentation layer.

    econsult view      # coloured day-by-day opening-hours table
    econsult status    # latest observed state
    econsult findings  # full findings readout
    econsult poll      # one manual read-only poll
"""
from __future__ import annotations

import textwrap

import click

from . import analyse
from . import config
from . import opening_hours
from . import store
from .spacing import spaced_output


# Window state -> display colour, shared by the status and poll commands.
_STATE_COLOUR = {"open": "green", "closed": "red", "unknown": "yellow"}


class ColouredGroup(click.Group):
    """Click group with a coloured command listing (as in the sibling CLIs)."""

    def main(self, *args, **kwargs):
        """Run the command with a blank line before and after its output (see spacing.py)."""
        with spaced_output():
            return super().main(*args, **kwargs)

    def format_commands(self, ctx, formatter):
        commands = []
        for subcommand in self.list_commands(ctx):
            cmd = self.get_command(ctx, subcommand)
            if cmd is None or cmd.hidden:
                continue
            commands.append((subcommand, cmd.get_short_help_str(limit=150)))
        if not commands:
            return
        col_width = max(len(name) for name, _ in commands) + 2
        help_col = 4 + col_width
        help_indent = " " * help_col
        available = max(formatter.width - help_col, 20)
        with formatter.section("Commands"):
            for name, help_text in commands:
                padding = " " * (col_width - len(name))
                name_str = click.style(name, fg="cyan")
                wrapped = textwrap.wrap(help_text, width=available)
                first = wrapped[0] if wrapped else ""
                rest = ("\n" + help_indent).join(wrapped[1:])
                full = (first + "\n" + help_indent + rest) if rest else first
                formatter.write(f"    {name_str}{padding}{full}\n")


@click.group(cls=ColouredGroup)
def cli():
    """econsult — monitor a GP eConsult clinical submission window."""


@cli.command("view")
@click.option("-x", "--everything", "everything", is_flag=True,
              help="Show every logged day rather than the weekly summary.")
def view_command(everything):
    """Weekly opening-hours pattern (-x for every logged day)."""
    days = opening_hours.assemble_days()
    if not days:
        click.echo("No days logged yet. The monitor writes to data/observations.jsonl.")
        return
    if everything:
        _render_all_days(days)
    else:
        _render_weekly(days)


def _render_weekly(days):
    """Day-of-week averages across the weeks logged, then the latest week in full."""
    click.echo(click.style("eConsult opening hours — weekly pattern", fg="green", bold=True))
    click.echo()
    stats = analyse.weekday_stats(days)
    # A day can open more than once, so "Opens at" has to fit the widest cell
    # we actually have — a fixed width shunts the Days/Weeks columns sideways.
    opens_w = analyse.opens_at_width(stats)

    header = f"  {'Day':10}  {'Avg open':10}  {'Opens at':{opens_w}}  {'Days':5}  {'Weeks':5}"
    click.echo(click.style(header, fg="cyan", bold=True))
    click.echo(click.style("  " + "-" * (40 + opens_w), fg="bright_black"))

    for weekday in analyse._WEEKDAY_ORDER:
        if weekday not in stats or weekday in analyse._WEEKEND:
            continue                      # weekends get one line below, not a row each
        row = stats[weekday]
        opens = analyse.opens_at_cell(row)
        note = analyse._weekday_note(row)
        cell = analyse.weekday_avg_cell(row)
        if row["days"]:
            avg = click.style(f"{cell:10}", fg="green", bold=True)
            line = (f"  {weekday:10}  {avg}  {opens:{opens_w}}  {row['days']:<5}  {row['weeks']:<5}"
                    + click.style(note, fg="bright_black"))
            click.echo(line)
        elif row["floor_avg"] is not None:
            # No day seen right through, but we know a floor: yellow, as the day
            # table does for a figure that is real but not final.
            avg = click.style(f"{cell:10}", fg="yellow", bold=True)
            line = (click.style(f"  {weekday:10}  ", fg="bright_black") + avg
                    + click.style(f"  {opens:{opens_w}}  {row['days']:<5}  {row['weeks']:<5}{note}",
                                  fg="bright_black"))
            click.echo(line)
        else:   # never seen open, or nothing observed at all — dimmed, not hidden
            line = f"  {weekday:10}  {cell:10}  {opens:{opens_w}}  {row['days']:<5}  {row['weeks']:<5}{note}"
            click.echo(click.style(line, fg="bright_black"))

    weekend = analyse._weekend_line(stats)
    if weekend:
        click.echo()
        click.echo(click.style(weekend, fg="bright_black"))

    bank_holidays = analyse.bank_holiday_line(days)
    if bank_holidays:
        click.echo()
        click.echo(click.style(bank_holidays, fg="bright_black"))

    start, week = analyse.recent_weekdays(days)
    if week:
        span = f"{analyse._pretty_date(start)} – {analyse._pretty_date(week[-1]['date'])}"
        click.echo()
        click.echo(click.style(f"  Latest week ({span})", fg="green", bold=True))
        header, rule = _day_table_header(week)
        click.echo(click.style(header, fg="cyan", bold=True))
        click.echo(click.style(rule, fg="bright_black"))
        _render_day_rows(week)

    click.echo()
    click.echo(click.style(f"  {len(days)} day(s) logged in total.  "
                           "Use -x to see every day.", fg="bright_black"))


def _day_table_header(days):
    """Header and rule for the day table, sized to the widest cells in it."""
    closed_w, dur_w = analyse.day_table_widths(days)
    day_w = analyse.day_col_width(days, 6)
    header = (f"  {'Date':10}  {'Day':{day_w}}  {'Opened':8}  "
              f"{'Closed':{closed_w}}  {'Open for':{dur_w}}")
    return header, "  " + "-" * (len(header) - 2)


def _render_day_rows(days):
    """The shared day-by-day table body — one line per open block."""
    closed_w, dur_w = analyse.day_table_widths(days)
    day_w = analyse.day_col_width(days, 6)
    for row in analyse.opening_hours_rows(days):
        cell = analyse.day_cell(row)
        if not row["blocks"]:
            line = f"  {row['date']:10}  {cell:{day_w}}  {'—':8}  {'—':{closed_w}}  {'—':{dur_w}}"
            click.echo(click.style(line, fg="bright_black"))   # no open observed
            continue
        for i, block in enumerate(row["blocks"]):
            closed, dur = analyse.block_cells(block)
            note = "" if i == 0 else "  (reopened)"
            date_cell = row["date"] if i == 0 else ""
            day_col = cell if i == 0 else ""
            line = (f"  {date_cell:10}  {day_col:{day_w}}  {block['opened']:8}  "
                    f"{closed:{closed_w}}  {dur:{dur_w}}{note}")
            if row["partial"]:
                click.echo(click.style(line, fg="yellow"))     # today / gap — provisional
            else:
                click.echo(click.style(line, fg="green"))      # a clean, reliable day


def _render_all_days(days):
    """Every logged day, with running averages — the original full view."""
    click.echo(click.style("eConsult opening hours", fg="green", bold=True))
    click.echo()
    header, rule = _day_table_header(days)
    click.echo(click.style(header, fg="cyan", bold=True))
    click.echo(click.style(rule, fg="bright_black"))

    _render_day_rows(days)

    stats = analyse.opening_hours_stats(days)
    click.echo()
    click.echo(f"  Days logged: {stats['days_logged']}   with an open observed: "
               + click.style(str(stats['days_with_open']), fg="green"))
    n = stats["reliable_count"]  # completed days that opened; non-open and provisional days excluded
    avg = click.style(analyse.fmt_duration(stats["avg"]), fg="green", bold=True)
    if n == 1:
        click.echo(f"  Open duration: {avg}  (from 1 open day so far)")
    elif n >= 2:
        click.echo(f"  Open duration over {n} open days: average {avg}, "
                   f"shortest {analyse.fmt_duration(stats['shortest'])}, "
                   f"longest {analyse.fmt_duration(stats['longest'])}")
    if stats["open_times"]:
        click.echo(f"  Open times seen: {click.style(', '.join(stats['open_times']), fg='cyan')}")
    if stats["by_weekday"]:
        click.echo("  By weekday (average open, reliable days):")
        for weekday in analyse._WEEKDAY_ORDER:
            if weekday in stats["by_weekday"]:
                click.echo(f"     {weekday:9} "
                           f"{click.style(analyse.fmt_duration(stats['by_weekday'][weekday]), fg='green')}"
                           f"  ({stats['weekday_counts'][weekday]} day)")
    if stats["bank_holidays"]:
        click.echo(click.style(f"  BH bank holiday ({stats['bank_holidays']} logged) — "
                               "kept out of the averages, as weekends are", fg="bright_black"))
    if any(row["partial"] for row in analyse.opening_hours_rows(days)):
        click.echo(click.style("  * provisional day — excluded from averages", fg="bright_black"))


@cli.command("status")
def status_command():
    """Latest observed state of the window."""
    records = store.read_all(config.LOG_PATH)
    if not records:
        click.echo("No polls logged yet.")
        return
    last = records[-1]
    colour = _STATE_COLOUR.get(last["state"], "white")
    click.echo(click.style("eConsult window", fg="green", bold=True))
    click.echo(f"  State:   {click.style(last['state'].upper(), fg=colour, bold=True)}")
    click.echo(f"  As of:   {last['ts_local']}  (route {last['route']}, http {last['http_status']})")
    click.echo(f"  Polls:   {len(records)} in today's log")


@cli.command("findings")
def findings_command():
    """Full findings readout (history + today)."""
    summaries = store.read_all(config.SUMMARY_PATH)
    records = store.read_all(config.LOG_PATH)
    click.echo(analyse.format_findings(summaries, records))


@cli.command("poll")
def poll_command():
    """Do one manual, read-only poll now."""
    from . import poll as poll_mod
    obs = poll_mod.poll_once(config.CLINICAL_PATH)
    colour = _STATE_COLOUR.get(obs["state"], "white")
    click.echo(f"{obs['ts_local']}  {click.style(obs['state'].upper(), fg=colour)}  "
               f"markers={obs['matched_markers']}")


if __name__ == "__main__":
    cli()
