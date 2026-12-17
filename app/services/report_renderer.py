"""Render a validated ``CompetitiveReport`` to Markdown and HTML.

The report is first converted into a small document model (headings, paragraphs, lists, tables
with inline citations). Two serialisers then produce Markdown and HTML from that same model,
so both formats always carry identical content. HTML output escapes every value.
"""

from __future__ import annotations

import html
from dataclasses import dataclass
from datetime import datetime

from app.schemas.report import (
    CompanyProfile,
    ComparisonRow,
    CompetitiveReport,
    EvidenceItem,
    Interpretation,
    PartyRole,
    SourcedFact,
)

# ------------------------------------------------------------------------ document model


@dataclass(frozen=True, slots=True)
class Cite:
    source_id: str
    url: str


@dataclass(frozen=True, slots=True)
class Em:
    text: str


@dataclass(frozen=True, slots=True)
class Strong:
    text: str


Inline = str | Cite | Em | Strong
Inlines = list[Inline]


@dataclass(slots=True)
class Heading:
    level: int
    text: str


@dataclass(slots=True)
class Para:
    inlines: Inlines


@dataclass(slots=True)
class Note:
    inlines: Inlines


@dataclass(slots=True)
class Bullets:
    items: list[Inlines]
    ordered: bool = False


@dataclass(slots=True)
class Table:
    header: list[str]
    rows: list[list[Inlines]]


Block = Heading | Para | Note | Bullets | Table

INTERPRETATION_TAG = Em("(AI interpretation)")
ROLE_LABEL = {
    PartyRole.COMPANY: "Your company",
    PartyRole.COMPETITOR_1: "Competitor 1",
    PartyRole.COMPETITOR_2: "Competitor 2",
}


class _Builder:
    def __init__(self, report: CompetitiveReport, sources: list[EvidenceItem]) -> None:
        self.r = report
        self.urls = {s.id: str(s.url) for s in sources}
        self.sources = sources
        self.blocks: list[Block] = []

    # -- helpers
    def cites(self, ids: list[str]) -> Inlines:
        out: Inlines = []
        for sid in ids:
            if sid in self.urls:
                out += [" ", Cite(sid, self.urls[sid])]
        return out

    def fact(self, f: SourcedFact) -> Inlines:
        return [f.statement, *self.cites(f.source_ids)]

    def interp(self, i: Interpretation) -> Inlines:
        out: Inlines = [i.statement]
        if i.reasoning:
            out += [" — ", i.reasoning]
        out += [" ", INTERPRETATION_TAG, *self.cites(i.supporting_source_ids)]
        return out

    def h(self, level: int, text: str) -> None:
        self.blocks.append(Heading(level, text))

    def bullets(self, items: list[Inlines], empty: str = "No verified information available.") -> None:
        self.blocks.append(Bullets(items) if items else Para([Em(empty)]))

    def name(self, role: PartyRole) -> str:
        for p in (self.r.company_profile, *self.r.competitor_profiles):
            if p.role == role:
                return p.name
        return ROLE_LABEL[role]

    def comparison(self, rows: list[ComparisonRow]) -> None:
        if not rows:
            self.blocks.append(Para([Em("No comparison data available.")]))
            return
        header = [
            "Dimension",
            self.name(PartyRole.COMPANY),
            self.name(PartyRole.COMPETITOR_1),
            self.name(PartyRole.COMPETITOR_2),
        ]
        body = []
        for row in rows:
            cells: list[Inlines] = [[row.dimension]]
            for cell in (row.company, row.competitor_1, row.competitor_2):
                cells.append(
                    [Em(cell.value)] if cell.status == "unavailable"
                    else [cell.value, *self.cites(cell.source_ids)]
                )
            body.append(cells)
        self.blocks.append(Table(header, body))

    def profile(self, p: CompanyProfile) -> None:
        self.h(3, f"{p.name} ({ROLE_LABEL[p.role]})")
        if p.website:
            self.blocks.append(Para([Strong("Website: "), p.website]))
        for title, facts in (
            ("Overview", p.overview),
            ("Products & services", p.products_services),
            ("Key features", p.key_features),
            ("Target customers & industries", p.target_customers),
            ("Positioning & value proposition", p.positioning),
            ("Differentiators / USPs", p.differentiators),
            ("Marketing & go-to-market", p.go_to_market),
        ):
            self.h(4, title)
            self.bullets([self.fact(f) for f in facts])
        self.h(4, "Pricing & packaging")
        pricing = p.pricing
        line: Inlines = [Strong("Status: "), pricing.status.value]
        if pricing.model:
            line += [" · ", Strong("Model: "), pricing.model]
        self.blocks.append(Para(line))
        if pricing.plans:
            self.blocks.append(
                Table(
                    ["Plan", "Price", "Billing", "Notes"],
                    [
                        [[pl.name], [pl.price, *self.cites(pl.source_ids)],
                         [pl.billing_period or "—"], [pl.notes or "—"]]
                        for pl in pricing.plans
                    ],
                )
            )
        if pricing.notes:
            self.blocks.append(Para([Em(pricing.notes)]))
        if p.unavailable_information:
            self.h(4, "Information not publicly available / not verified")
            self.bullets([[item] for item in p.unavailable_information])

    # -- document
    def build(self, *, generated_at: datetime, llm_label: str) -> list[Block]:
        r = self.r
        company = r.company_profile.name
        c1, c2 = (p.name for p in r.competitor_profiles)
        self.h(1, f"Competitive Analysis: {company} vs {c1} and {c2}")
        self.blocks.append(
            Note(
                [
                    f"Generated {generated_at:%Y-%m-%d %H:%M} UTC by {llm_label}. ",
                    "Statements followed by source links [S#] are facts taken from the cited "
                    "public pages. Items marked ",
                    INTERPRETATION_TAG,
                    " are AI-generated analysis, not verified facts. Information that could "
                    "not be verified is marked as unavailable.",
                ]
            )
        )

        self.h(2, "1. Executive summary")
        self.blocks.append(Para([r.executive_summary.summary, " ", INTERPRETATION_TAG]))
        if r.executive_summary.key_findings:
            self.h(3, "Key findings")
            self.bullets([self.interp(i) for i in r.executive_summary.key_findings])

        self.h(2, "2. Company profile")
        self.profile(r.company_profile)

        self.h(2, "3. Competitor profiles")
        for p in r.competitor_profiles:
            self.profile(p)

        self.h(2, "4. Competitive comparison")
        self.comparison(r.comparison_table)
        self.h(2, "5. Product & feature comparison")
        self.comparison(r.feature_comparison)
        self.h(2, "6. Pricing comparison")
        self.comparison(r.pricing_comparison)
        self.h(2, "7. Positioning & USP comparison")
        self.comparison(r.positioning_comparison)

        self.h(2, "8. Similarities & differences")
        self.h(3, "Similarities")
        self.bullets([self.interp(i) for i in r.similarities], "None identified.")
        self.h(3, "Differences")
        self.bullets([self.interp(i) for i in r.differences], "None identified.")

        self.h(2, "9. Strengths & weaknesses")
        for a in r.strengths_weaknesses:
            self.h(3, self.name(a.role))
            self.blocks.append(Para([Strong("Strengths")]))
            self.bullets([self.interp(i) for i in a.strengths], "None identified.")
            self.blocks.append(Para([Strong("Weaknesses")]))
            self.bullets([self.interp(i) for i in a.weaknesses], "None identified.")

        self.h(2, f"10. SWOT analysis — {company}")
        for title, items in (
            ("Strengths", r.swot.strengths),
            ("Weaknesses", r.swot.weaknesses),
            ("Opportunities", r.swot.opportunities),
            ("Threats", r.swot.threats),
        ):
            self.h(3, title)
            self.bullets([self.interp(i) for i in items], "None identified.")

        self.h(2, "11. Market opportunities")
        self.h(3, "Market gaps")
        self.bullets([self.interp(i) for i in r.market_gaps], "None identified.")
        self.h(3, "Underserved customer needs")
        self.bullets([self.interp(i) for i in r.underserved_needs], "None identified.")
        self.h(3, "Opportunities")
        self.bullets([self.interp(i) for i in r.opportunities], "None identified.")

        self.h(2, "12. Threats")
        self.bullets([self.interp(i) for i in r.threats], "None identified.")

        self.h(2, "13. Prioritised recommendations")
        for rec in r.recommendations:
            self.h(3, f"P{rec.priority}. {rec.title}")
            self.blocks.append(
                Para(
                    [Strong("Impact: "), rec.impact.value, " · ", Strong("Effort: "),
                     rec.effort.value, *([" · ", Strong("Timeframe: "), rec.timeframe]
                                         if rec.timeframe else []),
                     " ", INTERPRETATION_TAG]
                )
            )
            self.blocks.append(Para([rec.description]))
            self.blocks.append(
                Para([Strong("Why: "), rec.rationale, *self.cites(rec.supporting_source_ids)])
            )

        if r.action_items:
            self.h(2, "14. Action items")
            self.blocks.append(
                Bullets(
                    [
                        [a.action,
                         *([" — ", Em(f"owner: {a.owner}")] if a.owner else []),
                         *([" — ", Em(a.timeframe)] if a.timeframe else [])]
                        for a in r.action_items
                    ],
                    ordered=True,
                )
            )

        self.h(2, "15. Limitations")
        self.bullets([[x] for x in r.limitations], "None reported.")

        self.h(2, "16. Sources & references")
        if self.sources:
            self.blocks.append(
                Table(
                    ["ID", "Company", "Category", "Source", "Retrieved (UTC)"],
                    [
                        [[s.id], [s.company_name], [s.category.value],
                         [Cite(s.title or str(s.url), str(s.url))],
                         [f"{s.retrieved_at:%Y-%m-%d %H:%M}"]]
                        for s in self.sources
                    ],
                )
            )
        else:
            self.blocks.append(Para([Em("No sources were collected.")]))
        return self.blocks


# ----------------------------------------------------------------------------- serialisers


def _md_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").replace("*", "\\*")


def _md_inlines(inlines: Inlines) -> str:
    out = []
    for i in inlines:
        if isinstance(i, Cite):
            label = _md_text(i.source_id).replace("[", "(").replace("]", ")")
            url = i.url.replace(" ", "%20").replace("(", "%28").replace(")", "%29")
            out.append(f"[{label}]({url})")
        elif isinstance(i, Em):
            out.append(f"_{_md_text(i.text.strip())}_")
        elif isinstance(i, Strong):
            trailing = " " if i.text.endswith(" ") else ""
            out.append(f"**{_md_text(i.text.strip())}**{trailing}")
        else:
            out.append(_md_text(i))
    return "".join(out).strip()


def to_markdown(blocks: list[Block]) -> str:
    lines: list[str] = []
    for b in blocks:
        if isinstance(b, Heading):
            lines += [f"{'#' * b.level} {_md_text(b.text)}", ""]
        elif isinstance(b, Para):
            lines += [_md_inlines(b.inlines), ""]
        elif isinstance(b, Note):
            lines += [f"> {_md_inlines(b.inlines)}", ""]
        elif isinstance(b, Bullets):
            for n, item in enumerate(b.items, 1):
                lines.append(f"{f'{n}.' if b.ordered else '-'} {_md_inlines(item)}")
            lines.append("")
        elif isinstance(b, Table):
            lines.append("| " + " | ".join(_md_text(h) for h in b.header) + " |")
            lines.append("|" + "---|" * len(b.header))
            for row in b.rows:
                lines.append("| " + " | ".join(_md_inlines(c) for c in row) + " |")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _html_inlines(inlines: Inlines) -> str:
    out = []
    for i in inlines:
        if isinstance(i, Cite):
            out.append(
                f'<a href="{html.escape(i.url, quote=True)}" rel="noopener noreferrer" '
                f'target="_blank">[{html.escape(i.source_id)}]</a>'
            )
        elif isinstance(i, Em):
            out.append(f"<em>{html.escape(i.text)}</em>")
        elif isinstance(i, Strong):
            out.append(f"<strong>{html.escape(i.text)}</strong>")
        else:
            out.append(html.escape(i))
    return "".join(out)


_CSS = (
    "body{font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;max-width:960px;margin:24px auto;"
    "padding:0 16px;color:#1f2937;line-height:1.5}table{border-collapse:collapse;width:100%;margin:8px 0 16px}"
    "th,td{border:1px solid #d1d5db;padding:6px 8px;text-align:left;vertical-align:top;font-size:14px}"
    "th{background:#f3f4f6}blockquote{border-left:4px solid #6366f1;margin:8px 0;padding:8px 12px;"
    "background:#eef2ff}em{color:#6b7280}a{color:#4338ca}h1{font-size:26px}h2{margin-top:32px;"
    "border-bottom:1px solid #e5e7eb;padding-bottom:4px}"
)


def to_html(blocks: list[Block], title: str) -> str:
    parts = [
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">",
        f"<title>{html.escape(title)}</title><style>{_CSS}</style></head><body>",
    ]
    for b in blocks:
        if isinstance(b, Heading):
            parts.append(f"<h{b.level}>{html.escape(b.text)}</h{b.level}>")
        elif isinstance(b, Para):
            parts.append(f"<p>{_html_inlines(b.inlines)}</p>")
        elif isinstance(b, Note):
            parts.append(f"<blockquote>{_html_inlines(b.inlines)}</blockquote>")
        elif isinstance(b, Bullets):
            tag = "ol" if b.ordered else "ul"
            items = "".join(f"<li>{_html_inlines(i)}</li>" for i in b.items)
            parts.append(f"<{tag}>{items}</{tag}>")
        elif isinstance(b, Table):
            head = "".join(f"<th>{html.escape(h)}</th>" for h in b.header)
            rows = "".join(
                "<tr>" + "".join(f"<td>{_html_inlines(c)}</td>" for c in row) + "</tr>"
                for row in b.rows
            )
            parts.append(f"<table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>")
    parts.append("</body></html>")
    return "".join(parts)


@dataclass(frozen=True, slots=True)
class RenderedReport:
    markdown: str
    html: str


def render_report(
    report: CompetitiveReport,
    sources: list[EvidenceItem],
    *,
    generated_at: datetime,
    llm_label: str,
) -> RenderedReport:
    blocks = _Builder(report, sources).build(generated_at=generated_at, llm_label=llm_label)
    title = f"Competitive Analysis — {report.company_profile.name}"
    return RenderedReport(markdown=to_markdown(blocks), html=to_html(blocks, title))
