#!/usr/bin/env python3
"""Generate the Cursor Ad Agent walkthrough PDF.

Builds a designed HTML document and prints it to PDF with Playwright's
bundled Chromium. Regenerate with:

    python3 -m pip install playwright
    python3 -m playwright install chromium
    python3 scripts/generate_walkthrough_pdf.py
"""

from __future__ import annotations

from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
except ModuleNotFoundError:  # pragma: no cover - environment guard
    raise SystemExit(
        "playwright is required to regenerate the walkthrough PDF:\n"
        "    python3 -m pip install playwright\n"
        "    python3 -m playwright install chromium"
    )

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs" / "Cursor-Ad-Agent-Walkthrough.pdf"
HTML_TMP = ROOT / "docs" / ".walkthrough-render.html"


# ---------------------------------------------------------------------------
# Code snippets (kept out of f-strings because they contain backslashes)
# ---------------------------------------------------------------------------

CLONE_CMD = """git clone https://github.com/krusemediallc/cursor-ad-agent.git
cd cursor-ad-agent"""

MANUAL_SETUP = """test -e .env || cp .env.example .env
chmod 600 .env
test -e MASTER_CONTEXT.md || cp MASTER_CONTEXT.template.md MASTER_CONTEXT.md
./scripts/sync-skill.sh
./scripts/check-cursor-setup.sh"""

META_ENV = """META_ACCESS_TOKEN='your_long_lived_token_here'
META_AD_ACCOUNT_ID='act_1234567890'
META_PAGE_ID=''
META_IG_USER_ID=''
META_PIXEL_ID=''
META_API_VERSION='v23.0'"""

RESEARCH_PULL = """RUN="2026-07-12-meta-competitors"

python3 skills/competitor-ad-research/scripts/research_competitors.py \\
  --run "$RUN" \\
  --page "Competitor One=123456789" \\
  --page "Competitor Two=987654321" \\
  --countries US --days 365 --max-ads-per-page 100"""

RESEARCH_DOWNLOAD = """python3 skills/competitor-ad-research/scripts/extract_creatives.py \\
  --run "$RUN" --download"""

COMPETITOR_QUICK = """python3 shared/skills/meta-ad-builder/scripts/pull-competitor-ads.py \\
  --pages "BrandName" --limit 50"""

COPY_JSON = """{
  "bodies":       ["body 1", "body 2", "body 3", "body 4", "body 5"],
  "titles":       ["title 1", "title 2", "title 3", "title 4", "title 5"],
  "descriptions": ["desc 1", "desc 2", "desc 3"]
}"""

VALIDATE_COPY = """# Validate the finished copy set
python3 skills/human-ad-copy/scripts/validate_copy.py copy.json

# Optional: pull your account winners first and model them
python3 shared/skills/meta-ad-builder/scripts/pull-top-ads.py \\
  --date-preset last_30d --min-spend 100 --limit 15"""

LIST_DESTINATIONS = """python3 shared/skills/meta-ad-builder/scripts/list-meta-destinations.py \\
  --ad-account <ACCOUNT_ID> --campaign-id <CAMPAIGN_ID>"""

STRUCTURE_CMD = """python3 shared/skills/meta-ad-builder/scripts/create-campaign-structure.py --dry-run \\
  --campaign-name "Creative Test" --adset-name "Broad US 18-65" \\
  --budget-mode CBO --daily-budget 10000 \\
  --country US --age-min 18 --age-max 65 --gender all"""

DEPLOY_DRY = """python3 shared/skills/meta-ad-builder/scripts/deploy-ad.py --dry-run \\
  --ad-account <ACCOUNT_ID> --adset-id <ADSET_ID> \\
  --copy-file copy.json --link <DESTINATION_URL> \\
  --video path/to/creative.mp4 --run-id <RUN_ID>"""

DEPLOY_REAL = """python3 shared/skills/meta-ad-builder/scripts/deploy-ad.py \\
  --ad-account <ACCOUNT_ID> --adset-id <ADSET_ID> \\
  --copy-file copy.json --link <DESTINATION_URL> \\
  --video clip-a.mp4 --cta SIGN_UP --run-id <RUN_ID>"""

ACTIVATE_PREVIEW = """python3 shared/skills/meta-ad-builder/scripts/set-entity-status.py \\
  --entity-type ad --entity-id <AD_ID> --status ACTIVE"""

ACTIVATE_EXECUTE = """python3 shared/skills/meta-ad-builder/scripts/set-entity-status.py \\
  --entity-type ad --entity-id <AD_ID> --status ACTIVE \\
  --execute --confirm ACTIVATE"""

PERFORMANCE_POLL = """python3 skills/meta-performance-loop/scripts/poll_meta_performance.py \\
  --deployment-results outputs/meta-ads/<run>/deployment_results.json \\
  --lineage-run-id <RUN_ID> \\
  --min-spend 50 --winner-roas 2 --loser-roas 1 \\
  --winner-min-purchases 2"""

QUICK_REF = """# Setup + readiness
./scripts/setup.sh
./scripts/check-cursor-setup.sh --check-api

# Competitor research
python3 skills/competitor-ad-research/scripts/research_competitors.py \\
  --run "$RUN" --page "Name=ID"

# Account winners
python3 shared/skills/meta-ad-builder/scripts/pull-top-ads.py --date-preset last_30d

# Validate copy
python3 skills/human-ad-copy/scripts/validate_copy.py copy.json

# List Meta destinations
python3 shared/skills/meta-ad-builder/scripts/list-meta-destinations.py --ad-account act_XXX

# Dry-run deploy, then PAUSED deploy (same command minus --dry-run)
python3 shared/skills/meta-ad-builder/scripts/deploy-ad.py --dry-run ...

# Activate (separate, exact confirmation required)
python3 shared/skills/meta-ad-builder/scripts/set-entity-status.py \\
  --entity-type ad --entity-id <AD_ID> --status ACTIVE --execute --confirm ACTIVATE

# Performance
python3 skills/meta-performance-loop/scripts/poll_meta_performance.py \\
  --deployment-results <path>/deployment_results.json --min-spend 50 \\
  --winner-roas 2 --loser-roas 1 --winner-min-purchases 2"""


# ---------------------------------------------------------------------------
# HTML helpers
# ---------------------------------------------------------------------------

def esc(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def code(snippet: str, label: str = "terminal") -> str:
    lines = []
    for line in snippet.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            lines.append(f'<span class="c-comment">{esc(line)}</span>')
        elif not stripped:
            lines.append("&nbsp;")
        else:
            lines.append(esc(line))
    body = "\n".join(lines)
    return (
        '<figure class="term">'
        '<figcaption><i></i><i></i><i></i>'
        f"<span>{esc(label)}</span></figcaption>"
        f"<pre>{body}</pre></figure>"
    )


def prompt(text: str) -> str:
    return (
        '<div class="say"><div class="say-k">You, in Cursor chat</div>'
        f'<p>&ldquo;{esc(text)}&rdquo;</p></div>'
    )


def callout(kind: str, title: str, body: str) -> str:
    glyph = {"tip": "&#9733;", "warn": "&#9888;", "lock": "&#128274;"}.get(kind, "&#9432;")
    return (
        f'<aside class="co co-{kind}"><span class="co-glyph">{glyph}</span>'
        f"<div><b>{esc(title)}</b><p>{esc(body)}</p></div></aside>"
    )


def steps(items: list[tuple[str, str]]) -> str:
    cells = []
    for i, (t, b) in enumerate(items, 1):
        cells.append(
            f'<div class="step"><span class="step-n">{i:02d}</span>'
            f"<div><h4>{esc(t)}</h4><p>{esc(b)}</p></div></div>"
        )
    return f'<div class="steps">{"".join(cells)}</div>'


def table(headers: list[str], rows: list[list[str]]) -> str:
    th = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in rows
    )
    return f"<table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>"


def bullets(items: list[str]) -> str:
    return "<ul>" + "".join(f"<li>{esc(i)}</li>" for i in items) + "</ul>"


def section(num: str, kicker: str, title: str, body: str) -> str:
    return (
        f'<section class="sec" id="s{num}">'
        f'<header class="sec-h"><div class="sec-meta">'
        f'<span class="sec-n">{num}</span><span class="sec-k">{esc(kicker)}</span></div>'
        f"<h2>{esc(title)}</h2><div class='sec-rule'></div></header>"
        f"{body}</section>"
    )


def divider(part: str, title: str, blurb: str, chips: list[str]) -> str:
    chip_html = "".join(f'<span class="dv-chip">{esc(c)}</span>' for c in chips)
    return (
        f'<section class="dv"><div class="dv-in">'
        f'<div class="dv-part">{esc(part)}</div>'
        f"<h2>{esc(title)}</h2>"
        f'<div class="dv-rule"></div>'
        f"<p>{esc(blurb)}</p>"
        f'<div class="dv-chips">{chip_html}</div>'
        f"</div></section>"
    )


# ---------------------------------------------------------------------------
# Stylesheet (plain string; no f-string brace escaping needed)
# ---------------------------------------------------------------------------

CSS = (Path(__file__).resolve().parent / "walkthrough_pdf.css").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Document body
# ---------------------------------------------------------------------------

def build_html() -> str:
    cover_steps = [
        ("01", "Clone"), ("02", "Configure"), ("03", "Research"),
        ("04", "Create"), ("05", "Copy"), ("06", "Deploy"), ("07", "Measure"),
    ]
    cover_flow = "".join(
        f'<div class="cov-step"><span>{n}</span><b>{esc(t)}</b></div>'
        for n, t in cover_steps
    )

    toc_parts = [
        ("Part One &middot; Set Up", [
            ("01", "What This System Does"), ("02", "Prerequisites"),
            ("03", "Clone the Repository"), ("04", "First-Time Setup"),
            ("05", "Arcads API Credentials"), ("06", "Meta API Credentials"),
            ("07", "Open the Project in Cursor"), ("08", "The 10 Skills"),
        ]),
        ("Part Two &middot; Create", [
            ("09", "Competitive Research"), ("10", "Build AI Ads with Arcads"),
            ("11", "Write Meta Ad Copy"),
        ]),
        ("Part Three &middot; Ship &amp; Measure", [
            ("12", "Deploy PAUSED Ads"), ("13", "Activate Ads"),
            ("14", "Analyze Performance"), ("15", "End-to-End Orchestrator"),
            ("16", "Safety &amp; Best Practices"), ("17", "Troubleshooting"),
            ("18", "Quick Reference"),
        ]),
    ]
    toc_html = []
    for part_label, rows in toc_parts:
        toc_html.append(f'<div class="toc-part">{part_label}</div>')
        toc_html.append('<div class="toc-grid">')
        for n, t in rows:
            toc_html.append(f'<div class="toc-row"><span class="n">{n}</span><b>{t}</b></div>')
        toc_html.append("</div>")
    toc_block = "".join(toc_html)

    flow_nodes = [
        ("PHASE 1", "Research", "Competitor + account evidence"),
        ("PHASE 2", "Plan", "One-variable test matrix"),
        ("PHASE 3", "Create", "Arcads video and image assets"),
        ("PHASE 4", "Copy", "Validated 5/5/3 copy.json"),
        ("PHASE 5", "Deploy", "PAUSED upload to Meta"),
        ("PHASE 6", "Activate", "Separate confirmed step"),
        ("PHASE 7", "Measure", "ROAS thresholds, next test"),
    ]
    flow_html = '<div class="flow">' + "".join(
        f'<div class="flow-n"><i>{esc(k)}</i><b>{esc(t)}</b><span>{esc(s)}</span></div>'
        for k, t, s in flow_nodes
    ) + "</div>"

    skills = [
        ("Orchestrate", "ad-agent-orchestrator", "Full lifecycle with human approval gates G1 through G10."),
        ("Generate", "arcads-external-api", "Seedance, Sora, Veo, Kling, Nano Banana video + image generation."),
        ("Research", "competitor-ad-research", "Meta Ad Library pulls, ranking, and BRIEF.md handoffs."),
        ("Write", "human-ad-copy", "Direct-response frameworks, claim ledger, copy.json validation."),
        ("Deploy", "meta-ad-builder", "Destination discovery, PAUSED deploys, gated activation."),
        ("Measure", "meta-performance-loop", "Read-only Insights polling with your thresholds."),
        ("Design", "chatgpt-image-ad", "Typography-heavy and UI-mimicry still creatives."),
        ("Design", "nano-banana-image-ad", "Photoreal and lifestyle still creatives."),
        ("Clone", "image-ad-clone", "Reverse-engineer any ad into a reusable template."),
        ("Design", "generate-youtube-thumbnail", "High-CTR thumbnail batches via Nano Banana 2."),
    ]
    skills_html = '<div class="skills">' + "".join(
        f'<article class="skill"><i>{esc(k)}</i><b>{esc(n)}</b><p>{esc(d)}</p></article>'
        for k, n, d in skills
    ) + "</div>"

    sections: list[str] = []

    # ---- Part One ----
    sections.append(divider(
        "Part One", "Set Up",
        "Clone the repository, wire up your Arcads and Meta credentials, and open the "
        "workspace in Cursor. Fifteen minutes, one time.",
        ["Clone the repo", "Run setup.sh", "Arcads API key", "Meta access token",
         "Open in Cursor", "Meet the 10 skills"],
    ))

    sections.append(section("01", "Overview", "What This System Does", f"""
        <p class="lead">Cursor Ad Agent is an agent-operated Meta advertising workspace.
        You describe what you want in plain English inside Cursor; documented skills run
        the full ad lifecycle with <b>human approval at every step</b>.</p>
        {flow_html}
        {callout("lock", "Nothing spends money without you",
                 "Campaigns, ad sets, and ads are always created PAUSED. Activation is a "
                 "separate, deliberate command that requires the exact confirmation string ACTIVATE.")}
    """))

    sections.append(section("02", "Before you start", "Prerequisites", f"""
        <p class="lead">Install or confirm the following before your first run.</p>
        {table(["Tool", "Purpose"], [
            ["Python 3.9+ (3.12+ recommended)", "Core scripts and readiness checks"],
            ["Git, Bash, curl", "Cloning the repo and running setup scripts"],
            ["Cursor IDE", "The agent loads skills from .cursor/skills/"],
            ["Arcads account + API key", "AI video and image generation"],
            ["Meta token + ad account", "Deploying and measuring ads"],
            ["ffmpeg, jq, bc (optional)", "Multi-step video pipelines"],
            ["Node.js + npx hyperframes (optional)", "Caption burn-in workflows"],
        ])}
        <h3>macOS quick install</h3>
        {code("brew install python git ffmpeg jq bc node")}
    """))

    sections.append(section("03", "Step one", "Clone the Repository", f"""
        <p class="lead">Open Terminal and pull down the public repo.</p>
        {code(CLONE_CMD)}
        <p>Every command in this guide runs from the repository root unless stated otherwise.</p>
        {callout("tip", "No Arcads account yet?",
                 "Create one at arcads.ai/?via=Cursor, then grab your API key from "
                 "Dashboard > Settings > API.")}
    """))

    sections.append(section("04", "Step two", "First-Time Setup", f"""
        <p class="lead">One interactive script configures everything.</p>
        {code("./scripts/setup.sh")}
        {steps([
            ("Credentials", "Saves your Arcads API credentials to .env, which is never committed to git."),
            ("Verification", "Confirms the key with a read-only API request. No assets are generated."),
            ("Workspace memory", "Creates MASTER_CONTEXT.md, the agent's living memory for your brand."),
            ("Skill sync", "Copies the ten REST/local skills into .cursor/skills/."),
            ("Readiness check", "Runs a no-generation check so Cursor is ready on first open."),
        ])}
        <h3>Prefer manual setup?</h3>
        {code(MANUAL_SETUP)}
    """))

    sections.append(section("05", "Credentials", "Arcads API Credentials", f"""
        <p class="lead">Edit <code>.env</code> in the repo root. Single-quote any value with
        special characters.</p>
        <div class="opts">
          <div class="opt rec">
            <span class="opt-badge">Recommended</span>
            <h4>Option A &mdash; pre-encoded Basic auth</h4>
            <p>Copy it from Arcads Dashboard &gt; Settings &gt; API.</p>
            {code("ARCADS_BASIC_AUTH='Basic your_base64_credentials'", ".env")}
          </div>
          <div class="opt">
            <h4>Option B &mdash; API key only</h4>
            <p>Used as the HTTP Basic username with an empty password.</p>
            {code("ARCADS_API_KEY='your_key_here'", ".env")}
          </div>
        </div>
        {callout("tip", "Seeing 403 errors?",
                 "Some accounts reject Option B. Switch to ARCADS_BASIC_AUTH and re-verify.")}
        <h3>Verify any time</h3>
        {code("./scripts/check-cursor-setup.sh --check-api")}
        {callout("lock", "Keys never leave .env",
                 "Never paste credentials into chat, issues, screenshots, or committed files. "
                 "The agent reads .env automatically.")}
    """))

    sections.append(section("06", "Credentials", "Meta Marketing API Credentials", f"""
        <p class="lead">Add these when you are ready to deploy or measure ads.
        They power the meta-ad-builder and performance-loop skills.</p>
        {code(META_ENV, ".env")}
        {steps([
            ("Create a Business app", "At developers.facebook.com, create or select a Business-type app."),
            ("Add Marketing API", "Attach the Marketing API product to the app."),
            ("Generate a token", "Use Graph API Explorer with ads_management and ads_read scopes."),
            ("Make it long-lived", "Exchange for a long-lived token (roughly 60 days)."),
            ("Collect your IDs", "Ad account (act_...), Page ID, and Instagram account ID."),
            ("Install deploy deps", "pip install -r shared/skills/meta-ad-builder/scripts/requirements.txt"),
        ])}
    """))

    sections.append(section("07", "Workspace", "Open the Project in Cursor", f"""
        <p class="lead">In Cursor choose <b>File &gt; Open Folder</b> and select the
        cursor-ad-agent directory. The agent auto-loads AGENTS.md, the ten synced skills,
        and your MASTER_CONTEXT.md memory file.</p>
        <h3>Then just talk to it</h3>
        {prompt("Research competitor ads for [Brand A] and [Brand B]")}
        {prompt("Make a 12-second Seedance UGC video for my product")}
        {prompt("Write Meta copy modeled on my top-performing ads")}
        {prompt("Deploy this creative as a PAUSED Meta ad in ad set [ID]")}
        <h3>Feed MASTER_CONTEXT.md once, benefit forever</h3>
        {bullets([
            "Default product and Arcads project folder",
            "Credit cost estimates per model",
            "Brand voice, audience, banned words",
            "Verified facts the agent may cite in copy",
            "Dated changelog of decisions and learnings",
        ])}
        {callout("tip", "REST by default",
                 "Arcads MCP skills are optional extras. The default workflows are REST/local "
                 "and need nothing beyond .env.")}
    """))

    sections.append(section("08", "Capabilities", "The 10 Skills", f"""
        <p class="lead">After <code>./scripts/sync-skill.sh</code>, Cursor exposes exactly
        these ten REST/local skills. Each one owns a phase of the lifecycle.</p>
        {skills_html}
    """))

    # ---- Part Two ----
    sections.append(divider(
        "Part Two", "Create",
        "Pull competitor evidence from the Meta Ad Library, generate video and image "
        "creatives with Arcads, and write validated direct-response copy.",
        ["Ad Library research", "BRIEF.md handoff", "Seedance 2.0 video",
         "Nano Banana stills", "Claim-aware copy", "copy.json validation"],
    ))

    sections.append(section("09", "Evidence first", "Competitive Research", f"""
        <p class="lead">The competitor-ad-research skill pulls Meta Ad Library evidence,
        preserves every copy variant, optionally downloads creatives, and writes a
        BRIEF.md ready for cloning.</p>
        {code("python3 -m pip install -r skills/competitor-ad-research/requirements.txt")}
        <h3>Phase 1 &mdash; pull metadata and full copy</h3>
        {code(RESEARCH_PULL)}
        <p>Output lands at <code>outputs/competitor-research/&lt;run&gt;/ads.json</code>.</p>
        {callout("warn", "Never guess a page",
                 "Use numeric Page IDs where possible. And remember: Ad Library longevity is a "
                 "proxy for adaptation leverage, not proof of ROAS.")}
        <h3>Phase 2 &mdash; optional creative download</h3>
        {code(RESEARCH_DOWNLOAD)}
        <h3>Quick pull via meta-ad-builder</h3>
        {code(COMPETITOR_QUICK)}
    """))

    sections.append(section("10", "Creative engine", "Build AI Ads with Arcads", f"""
        <p class="lead">Seedance 2.0 is the flagship video model; Nano Banana 2 is the
        default still-image model. Drop reference images into the gitignored
        <code>references/</code> folders and the agent uses them automatically.</p>
        <div class="refs">
          <div class="ref"><b>references/influencers/</b><span>People to recreate as AI characters</span></div>
          <div class="ref"><b>references/products/</b><span>Product photos for showcase shots</span></div>
          <div class="ref"><b>references/aesthetics/</b><span>Style boards: ugc-selfie, cinematic&hellip;</span></div>
        </div>
        {callout("warn", "Credits are approved before every generation",
                 "The agent must present an estimated credit cost and wait for your approval "
                 "before any paid call. Estimates only; confirm exact pricing in your Arcads dashboard.")}
        <h3>Seedance UGC video</h3>
        {prompt("Make a 12-second Seedance UGC video: woman in a kitchen holding the product, says she stopped buying [competitor]")}
        <h3>Still image, then animate</h3>
        {prompt("Generate a Nano Banana still of Sofia holding the product, then animate the approved frame with Veo 3.1")}
        <h3>Static image ads from the 37-template library</h3>
        {prompt("Make an Apple Notes-style static ad for my product using chatgpt-image-ad")}
        <p>Everything saves under <code>outputs/</code> and logs to
        <code>logs/arcads-api.jsonl</code> for future cost estimates.</p>
    """))

    sections.append(section("11", "Words that sell", "Write Meta Ad Copy", f"""
        <p class="lead">The human-ad-copy skill writes direct-response primary text,
        headlines, and descriptions. The house standard is <b>5 bodies, 5 titles,
        3 descriptions</b> per ad.</p>
        {steps([
            ("Claim ledger", "Every material claim gets a verified source before drafting."),
            ("Different angles", "Five genuinely different bets, never five paraphrases."),
            ("Plain language", "Real observations and receipts. No em dashes, ever."),
            ("Validate", "Run the deterministic validator; fix every HARD finding."),
        ])}
        <h3>copy.json &mdash; the handoff format meta-ad-builder deploys from</h3>
        {code(COPY_JSON, "copy.json")}
        {code(VALIDATE_COPY)}
        {callout("warn", "The em dash ban is permanent",
                 "The validator treats any em dash in ad copy as a HARD failure that blocks deployment.")}
    """))

    # ---- Part Three ----
    sections.append(divider(
        "Part Three", "Ship & Measure",
        "Deploy PAUSED ads to your target account, activate them with an explicit "
        "confirmation, and let read-only performance polling call winners and losers.",
        ["List destinations", "Dry-run first", "PAUSED deploy", "Gated activation",
         "ROAS thresholds", "Next-test recommendation"],
    ))

    sections.append(section("12", "To your account", "Deploy PAUSED Ads", f"""
        <p class="lead">meta-ad-builder turns a finished creative plus copy.json into
        PAUSED Meta ads. Four moves: list, structure, dry-run, deploy.</p>
        <h3>1 &middot; List destinations (read-only)</h3>
        {code(LIST_DESTINATIONS)}
        <h3>2 &middot; Optional PAUSED structure</h3>
        {code(STRUCTURE_CMD)}
        <p>Review the payload, then re-run without <code>--dry-run</code>. New campaigns and
        ad sets are always PAUSED; there is no ACTIVE creation option.</p>
        <h3>3 &middot; Dry-run the deployment</h3>
        {code(DEPLOY_DRY)}
        <h3>4 &middot; Deploy for real (still PAUSED)</h3>
        {code(DEPLOY_REAL)}
        {callout("tip", "Always pass --run-id",
                 "It writes lineage so the performance loop can join your deployment automatically. "
                 "Results land in outputs/meta-ads/<timestamp>/deployment_results.json.")}
    """))

    sections.append(section("13", "The safety gate", "Activate Ads", f"""
        <p class="lead">Creation and activation are intentionally separate commands.
        Preview first, then execute with the exact confirmation string.</p>
        <h3>Preview (no mutation)</h3>
        {code(ACTIVATE_PREVIEW)}
        <h3>Execute</h3>
        {code(ACTIVATE_EXECUTE)}
        {callout("warn", "Check the whole hierarchy",
                 "An ACTIVE ad still cannot deliver while its ad set or campaign is PAUSED. Confirm "
                 "account, hierarchy, and budgets in Ads Manager before activating.")}
    """))

    sections.append(section("14", "Close the loop", "Analyze Performance", f"""
        <p class="lead">meta-performance-loop is read-only. It polls Meta Insights,
        classifies each ad against <b>your</b> thresholds, and recommends the next test.
        It never invents profitability goals.</p>
        {code("python3 -m pip install -r skills/meta-performance-loop/requirements.txt")}
        {code(PERFORMANCE_POLL)}
        {bullets([
            "Confirm the exact conversion action type first: purchase, omni_purchase, and offsite_conversion.fb_pixel_purchase are distinct.",
            "Metrics computed: spend, revenue, purchases, ROAS, CPA, CTR, CPM, frequency.",
            "Snapshots append to local performance history and lineage as performance.snapshot events.",
        ])}
    """))

    sections.append(section("15", "One guided run", "End-to-End Orchestrator", f"""
        <p class="lead">Want the whole lifecycle in a single guided session? Ask for the
        orchestrator. It sequences every phase behind human approval gates G1&ndash;G10.</p>
        {prompt("Run the full ad agent: research competitors, rank opportunities, generate creatives, write Meta copy, deploy PAUSED, and set up performance polling")}
        {table(["Gate", "What you approve"], [
            ["G1  Research selection", "Exact competitor sources, or an explicit no-source path"],
            ["G2  Test matrix", "Hypothesis, cells, and the one variable under test"],
            ["G4  Arcads credits", "Estimated generation cost, before any paid call"],
            ["G5  Asset selection", "The exact local creative files to move forward"],
            ["G6  Copy approval", "The validated copy.json"],
            ["G7  Meta dry-run", "The exact offline dry-run command"],
            ["G8  Deploy approval", "That reviewed payload, deployed PAUSED"],
            ["G9  Activation", "The separate spend-enabling confirmation"],
        ])}
        <p>Every run appends to the ledger at <code>outputs/ad-agent/lineage.jsonl</code>.</p>
    """))

    sections.append(section("16", "House rules", "Safety & Best Practices", f"""
        {bullets([
            "All Meta entities are created PAUSED. Activation requires --execute --confirm ACTIVATE.",
            "Arcads credit totals are always estimates; confirm exact pricing in your dashboard.",
            "Never commit .env or MASTER_CONTEXT.md. Both are gitignored.",
            "Populate MASTER_CONTEXT.md early: brand voice, default product, credit costs.",
            "Re-run ./scripts/check-cursor-setup.sh --check-api after any credential change.",
            "Edit skills under skills/, then ./scripts/sync-skill.sh. Never edit .cursor/skills/ directly.",
            "In orchestrated runs, any scoped change invalidates prior gate receipts.",
        ])}
        {callout("lock", "The core invariant",
                 "No creation path can produce an ACTIVE spend-capable entity. Spending money always "
                 "requires a separate, explicit, human-confirmed action.")}
    """))

    sections.append(section("17", "When things break", "Troubleshooting", f"""
        {table(["Symptom", "Fix"], [
            ["Arcads returns 401 / 403", "Switch to ARCADS_BASIC_AUTH, then re-run check-cursor-setup.sh --check-api"],
            [".env or MASTER_CONTEXT.md missing", "Run ./scripts/setup.sh"],
            ["Skills not visible in Cursor", "Run ./scripts/sync-skill.sh and reopen the folder"],
            ["Meta deploy fails", "Confirm ads_management scope, account ID, Page ID, and ad set ID"],
            ["copy.json HARD failure", "Remove em dashes, fix field lengths and duplicate variants"],
            ["Performance loop can't find the run", "Pass --lineage-run-id matching the deploy --run-id"],
            ["Competitor page unresolved", "Re-run with the explicit numeric ID: 'Label=123456789'"],
        ])}
        {callout("tip", "Want human help beyond the docs?",
                 "The repository author runs The Ai Ads Alchemists community at "
                 "skool.com/mrpaidsocial for setup help and media-buying strategy.")}
    """))

    sections.append(section("18", "Cheat sheet", "Quick Reference", f"""
        <p class="lead">The whole lifecycle, one screen.</p>
        {code(QUICK_REF)}
    """))

    content = "\n".join(sections)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Cursor Ad Agent &mdash; Operator Guide</title>
<link rel="preconnect" href="https://fonts.googleapis.com" />
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,opsz,wght@0,9..144,400..700;1,9..144,400..700&family=Inter:wght@300..800&family=JetBrains+Mono:wght@400;700&display=swap" rel="stylesheet" />
<style>{CSS}</style>
</head>
<body>

<section class="cover">
  <div class="cover-in">
    <span class="cov-tag"><i></i>Operator Guide &middot; July 2026</span>
    <h1>Cursor<br/>Ad Agent<br/><em>Playbook.</em></h1>
    <p class="cov-sub">From <b>repo clone</b> to competitor research, AI creative
    generation, validated Meta copy, <b>PAUSED deployment</b>, and read-only
    performance analysis. Human-approved at every gate.</p>
    <div class="cov-flow">{cover_flow}</div>
    <div class="cov-foot">
      <span>github.com/krusemediallc/cursor-ad-agent</span>
      <span>arcads.ai/?via=Cursor</span>
    </div>
  </div>
</section>

<section class="toc">
  <h2>Contents</h2>
  <p class="toc-sub">Eighteen sections across three parts. Read Part One once; live in Parts Two and Three.</p>
  {toc_block}
</section>

{content}

<section class="end">
  <div class="end-in">
    <h2>Ready to run your first campaign?</h2>
    <div class="end-rule"></div>
    <p>Open the repo in Cursor, run <code>./scripts/setup.sh</code>, and ask the agent
    to take you from research to a PAUSED deploy in one guided session. You approve
    every gate. It does everything else.</p>
    <div class="end-links">
      <span>github.com/krusemediallc/cursor-ad-agent</span>
      <span>skool.com/mrpaidsocial</span>
    </div>
  </div>
</section>

</body>
</html>"""


# ---------------------------------------------------------------------------
# Render
# ---------------------------------------------------------------------------

def render_pdf(html: str, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    HTML_TMP.write_text(html, encoding="utf-8")
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(HTML_TMP.as_uri(), wait_until="networkidle")
            page.evaluate("document.fonts.ready")
            page.pdf(
                path=str(output),
                prefer_css_page_size=True,
                print_background=True,
            )
            browser.close()
    finally:
        HTML_TMP.unlink(missing_ok=True)


def main() -> None:
    render_pdf(build_html(), OUTPUT)
    print(f"Wrote {OUTPUT}")


if __name__ == "__main__":
    main()
