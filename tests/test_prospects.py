"""Prospect research: discovery, scoring, the list and its rules, export, and the MCP tools."""

from __future__ import annotations

import csv
import json
import shlex
import stat
import sys
from pathlib import Path

import anyio
import pytest
from conftest import add_test_account, make_settings
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from social_video_mcp import prospects as pros

FAKE = Path(__file__).with_name("fake_gallery_dl.py")
FAKE_CMD = f"{shlex.quote(sys.executable)} {shlex.quote(str(FAKE))}"
DAY = 86400


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Settings, an Instagram account named devoratechfr, the fake gallery-dl and no pauses."""
    log = tmp_path / "gdl-calls.jsonl"
    monkeypatch.setenv("SOCIAL_VIDEO_MCP__GALLERY_DL", FAKE_CMD)
    monkeypatch.setenv("FAKE_GDL_LOG", str(log))
    monkeypatch.setenv("SOCIAL_VIDEO_MCP__NO_PAUSE", "1")
    settings = make_settings(tmp_path)
    cookies = add_test_account(settings, "instagram", "devoratechfr")
    return settings, cookies, log


def _calls(log: Path) -> list[list[str]]:
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def _campaign(**kw) -> pros.Campaign:
    base = dict(name="Nails Toulouse", platform="instagram", city="Toulouse", keywords=["ongle", "nail", "prothésiste"],
                hashtags=["nailstoulouse"], seeds=["supplier"], offer="Un site vitrine avec réservation, 290 €")
    base.update(kw)
    return pros.Campaign(**base)


# --------------------------------------------------------------------------- small pieces


@pytest.mark.parametrize(("link", "bio", "expected"), [
    ("https://www.fresha.com/a/lu-nails", "", ("booking", "Fresha")),
    ("https://www.planity.com/lu", "", ("booking", "Planity")),
    ("https://linktr.ee/lu", "", ("link_page", "Linktree")),
    ("https://app.iarabeauty.com/pro/lu-beauty", "", ("booking", "Iara")),
    ("https://bento.me/lu", "", ("link_page", "Bento")),
    ("https://urls.fr/AbC12", "", ("short_link", "urls.fr")),
    ("https://dikidi.net/123456", "", ("booking", "Dikidi")),
    ("https://wa.me/33600000000", "", ("messaging", "WhatsApp")),
    ("https://lunails.fr/", "", ("website", "lunails.fr")),
    ("https://www.instagram.com/lu_backup/", "", ("none", None)),
    (None, "RDV: lu@gmail.com 📍Toulouse", ("none", None)),
    (None, "Mon site : www.lunails.fr", ("website", "lunails.fr")),
    (None, "Réservez sur fresha.com/a/lu", ("booking", "Fresha")),
    (None, "", ("none", None)),
])
def test_classify_link(link, bio, expected):
    assert pros.classify_link(link, bio) == expected


def test_niche_words():
    text = pros.fold("Angel Lashes 🦋 snail farm | #barbienails Toulouse, pose gel X")
    assert pros.mentions(text, "gel") and pros.mentions(text, "nails") and pros.mentions(text, "lash")
    assert not pros.mentions(pros.fold("Angel snail"), "gel") and not pros.mentions(pros.fold("snail"), "nail")
    assert not pros.mentions(text, "")


def test_prices_and_fold():
    assert pros._prices(["Gel X 55€", "remplissage 45 € ", "pose 85 euros", "en 2026", "TVA 20%", "1 €"]) == [45, 55, 85]
    assert pros.fold("  Prothésiste   ONGULAIRE ") == "prothesiste ongulaire"


# --------------------------------------------------------------------------- the list


def _prospect(handle: str, **kw) -> pros.Prospect:
    base = dict(platform="instagram", handle=handle, campaign="Nails Toulouse", url=f"https://www.instagram.com/{handle}/",
                name=handle.title(), score=4)
    base.update(kw)
    return pros.Prospect(**base)


def test_store_campaigns_and_upsert(tmp_path):
    settings = make_settings(tmp_path)
    store = pros.ProspectStore(settings)
    store.save_campaign(_campaign())
    assert store.campaign("nails toulouse").name == "Nails Toulouse"
    assert store.campaign("toulouse").name == "Nails Toulouse"  # part of the name
    with pytest.raises(pros.ProspectError, match="No campaign named"):
        store.campaign("lyon")

    p = store.upsert(_prospect("nails_lu"))
    store.save_draft(p, "Salut Lu ! J'ai vu ton Gel X pastel…")
    store.set_status(p, "contacted", "envoyé depuis devoratechfr")
    again = store.upsert(_prospect("nails_lu", score=6))  # read again later: what the user did is kept
    assert (again.status, again.score, again.draft) == ("contacted", 6, "Salut Lu ! J'ai vu ton Gel X pastel…")
    assert again.contacted_at and again.notes[0].endswith("envoyé depuis devoratechfr")
    store.save()

    path = settings.config_dir / "prospects.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    reloaded = pros.ProspectStore(settings)
    assert reloaded.find("@NAILS_LU").status == "contacted"
    assert reloaded.find("https://www.instagram.com/nails_lu/").handle == "nails_lu"


def test_drafts_must_be_personal(tmp_path):
    store = pros.ProspectStore(make_settings(tmp_path))
    lu, ines = store.upsert(_prospect("nails_lu", name="Lu")), store.upsert(_prospect("nails_ines", name="Inès"))
    template = ("Salut {}, j'ai vu ton travail et il est top ! Je crée des sites pour les prothésistes ongulaires "
                "de Toulouse, avec la réservation intégrée. Ça te dirait d'en parler ? Si ce n'est pas le moment, "
                "dis-le moi et je ne te recontacte pas.")
    store.save_draft(lu, template.format("Lu"))
    assert lu.status == "drafted"
    with pytest.raises(pros.ProspectError, match="same as the one prepared for @nails_lu"):
        store.save_draft(ines, template.format("Inès"))  # only the name differs: a template
    reworded = ("Coucou Inès, ton travail est top ! Je fais des sites pour les prothésistes ongulaires de Toulouse, "
                "avec la réservation intégrée. Ça te dit d'en parler ? Si ce n'est pas le moment, dis-le moi et je ne "
                "te recontacte pas.")
    with pytest.raises(pros.ProspectError, match="same as the one prepared for @nails_lu"):
        store.save_draft(ines, reworded)  # a few words changed: still the template
    store.save_draft(ines, "Bonjour Inès, ton site ines-ongles.fr est déjà en ligne : je m'occupe aussi de la "
                           "visibilité Google des onglerie toulousaines. Est-ce que ça t'intéresse qu'on regarde "
                           "ensemble ce qu'il donne sur mobile ? Sinon, aucun souci, je ne te relance pas.")
    with pytest.raises(pros.ProspectError, match="too long"):
        store.save_draft(ines, "x" * 1001)
    with pytest.raises(pros.ProspectError, match="empty"):
        store.save_draft(ines, "   ")


def test_do_not_contact_forgets_everything_but_the_handle(tmp_path):
    settings = make_settings(tmp_path)
    store = pros.ProspectStore(settings)
    p = store.upsert(_prospect("nails_dnc", bio="Ongles Toulouse", draft="Salut"))
    store.set_status(p, "do_not_contact")
    text = (settings.config_dir / "prospects.json").read_text()
    assert "Ongles Toulouse" not in text and "instagram:nails_dnc" in text
    assert store.known("instagram", "NAILS_DNC")
    with pytest.raises(pros.ProspectError, match="not in the prospect list"):
        store.find("nails_dnc")


def test_retention(tmp_path):
    settings = make_settings(tmp_path)
    clock = [1_800_000_000.0]
    store = pros.ProspectStore(settings, clock=lambda: clock[0])
    for handle, status in (("old_new", "new"), ("old_contacted", "contacted"), ("fresh", "new")):
        p = store.upsert(_prospect(handle))
        p.status = status
    store.prospects["instagram:fresh"].updated_at = clock[0] + 80 * DAY
    store.save()
    clock[0] += 91 * DAY  # never contacted after 90 days: forgotten; contacted: kept
    store.load()
    assert sorted(p.handle for p in store.prospects.values()) == ["fresh", "old_contacted"]
    clock[0] += 3 * 365 * DAY
    store.load()
    assert not store.prospects


# --------------------------------------------------------------------------- discovery and scoring


def test_discover_hashtags_skips_me_known_and_dnc(world):
    settings, cookies, log = world
    store = pros.ProspectStore(settings)
    store.upsert(_prospect("nails_ines"))
    store.do_not_contact["instagram:beauty_big"] = 1.0
    found, notes = pros.discover(_campaign(), "hashtags", cookies, store, 10, me="devoratechfr")
    assert [c.handle for c in found] == ["nails_lu", "nails_private"]  # nails_lu twice: first
    assert found[0].source == "#nailstoulouse" and found[0].seen == 2
    assert any("asked not to be contacted" in n for n in notes)
    call = next(c for c in _calls(log) if any("explore/tags" in a for a in c))
    assert "--cookies" in call and "max-posts=20" in call


def test_discover_closed_hashtag_says_what_to_use_instead(world):
    settings, cookies, _ = world
    store = pros.ProspectStore(settings)
    found, notes = pros.discover(_campaign(hashtags=["closedtag", "nailstoulouse"]), "hashtags", cookies, store, 10,
                                 me="devoratechfr")
    assert "nails_lu" in [c.handle for c in found]  # the other hashtag still works
    assert any("closedtag" in n and "no longer lists" in n and "seeds" in n for n in notes)


def test_discover_seeds_and_saved(world):
    settings, cookies, log = world
    store = pros.ProspectStore(settings)
    store.do_not_contact["instagram:nails_dnc"] = 1.0
    found, _ = pros.discover(_campaign(), "seeds", cookies, store, 10, me="devoratechfr")
    assert [c.handle for c in found] == ["nails_lea", "nails_lu"]  # the private account is left out
    found, _ = pros.discover(_campaign(keywords=["lu"]), "seeds", cookies, store, 10, me="devoratechfr")
    assert [c.handle for c in found] == ["nails_lu", "nails_lea"]  # the niche word in the name: read first
    assert found[0].source == "followed by @supplier"
    call = next(c for c in _calls(log) if any("/following" in a for a in c))
    assert call[call.index("--child-range") + 1] == "1-300"

    found, _ = pros.discover(_campaign(), "saved", cookies, store, 10, me="devoratechfr")
    assert [c.handle for c in found] == ["nails_sara", "cooking_guy"]
    assert any(a.endswith("instagram.com/devoratechfr/saved/") for a in _calls(log)[-1])

    with pytest.raises(pros.ProspectError, match="can be found from"):
        pros.discover(_campaign(), "liked", cookies, store, 10, me="devoratechfr")
    with pytest.raises(pros.ProspectError, match="no seed accounts"):
        pros.discover(_campaign(seeds=[]), "seeds", cookies, store, 10, me="devoratechfr")


def test_discover_tiktok_saved(world):
    settings, _, log = world
    store = pros.ProspectStore(settings)
    camp = _campaign(platform="tiktok", hashtags=[], seeds=[])
    found, _ = pros.discover(camp, "saved", None, store, 5, me="me_tt")
    assert [(c.handle, c.seen) for c in found] == [("tt_nails_a", 2), ("tt_nails_b", 1)]
    assert "tiktok-range=1-20" in _calls(log)[-1]


def test_qualify_scores_with_reasons(world):
    settings, cookies, _ = world
    camp = _campaign()
    lu = pros.qualify("nails_lu", camp, settings, cookies, "#nailstoulouse")
    assert (lu.link_kind, lu.link_label, lu.followers, lu.prices) == ("booking", "Fresha", 3290, [45, 55])
    assert lu.places == ["Toulouse"] and lu.best_post and lu.last_post
    reasons = " | ".join(lu.reasons)
    for part in ("+2 in Toulouse", "+2 niche", "+2 no website of their own (link: Fresha)", "+1 posted in the last 30 days",
                 "+1 3290 followers", "+1 shows prices (45–55 €)", "+1 engaged audience"):
        assert part in reasons
    assert lu.score == 10

    ines = pros.qualify("nails_ines", camp, settings, cookies)
    assert "-2 already has a website (ines-ongles.fr)" in ines.reasons and ines.score < lu.score
    big = pros.qualify("beauty_big", camp, settings, cookies)
    assert "-3 nothing links it to Toulouse" in big.reasons and any("large account" in r for r in big.reasons)
    assert big.score < 0

    lea = pros.qualify("nails_lea", camp, settings, cookies)
    assert lea.link_kind == "none" and lea.prices == [40]  # the e-mail in her bio is not a website

    tiktok = pros.qualify("tt_nails_b", _campaign(platform="tiktok", hashtags=[], seeds=[]), settings, None)
    assert (tiktok.link_kind, tiktok.link_label) == ("website", "nails-b.fr")
    assert "-3 nothing links it to Toulouse" in tiktok.reasons


def test_qualify_private_account(world):
    settings, cookies, _ = world
    with pytest.raises(pros.ProspectError, match="@nails_private"):
        pros.qualify("nails_private", _campaign(), settings, cookies)


def test_export(tmp_path):
    store = pros.ProspectStore(make_settings(tmp_path))
    lu = store.upsert(_prospect("nails_lu", reasons=["+2 in Toulouse"], prices=[45, 55], followers=3290))
    store.save_draft(lu, "Salut Lu !\nJe m'appelle Kevin.")
    store.upsert(_prospect("nails_lea", score=2))
    md, csv_path, n = pros.export(store, tmp_path / "out", "Nails Toulouse")
    assert n == 2 and md.name.startswith("prospects-nails-toulouse-")
    text = md.read_text(encoding="utf-8")
    assert "## @nails_lu (instagram) — score +4 — drafted" in text and "> Salut Lu !\n> Je m'appelle Kevin." in text
    raw = csv_path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # BOM: Excel reads the accents right
    rows = list(csv.reader(csv_path.open(encoding="utf-8-sig"), delimiter=";"))
    assert rows[0][:3] == ["platform", "handle", "profile"] and rows[1][1] == "@nails_lu"
    assert rows[1][12] == "Salut Lu !\nJe m'appelle Kevin." and rows[1][10] == "45 55"
    with pytest.raises(pros.ProspectError, match="Nothing to export"):
        pros.export(store, tmp_path / "out", status="won")


# --------------------------------------------------------------------------- MCP


def _params(tmp_path: Path, log: Path, enabled: bool = True) -> StdioServerParameters:
    import os

    env = {**os.environ, "SOCIAL_VIDEO_MCP_CACHE_DIR": str(tmp_path / "cache"),
           "SOCIAL_VIDEO_MCP_CONFIG_DIR": str(tmp_path / "config"), "SOCIAL_VIDEO_MCP__GALLERY_DL": FAKE_CMD,
           "FAKE_GDL_LOG": str(log), "SOCIAL_VIDEO_MCP__NO_PAUSE": "1",
           "SOCIAL_VIDEO_MCP_PROSPECTS": "1" if enabled else "0"}
    return StdioServerParameters(command=sys.executable, args=["-m", "social_video_mcp"], env=env)


def _text(result) -> str:
    return "\n".join(c.text for c in result.content if c.type == "text")


def test_mcp_prospects_disabled_by_default(tmp_path):
    async def go():
        async with Client(_params(tmp_path, tmp_path / "log", enabled=False)) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            assert not any(n.startswith("prospect") for n in names) and "profile_analyze" in names

    anyio.run(go)


def test_mcp_prospect_workflow(tmp_path):
    settings = make_settings(tmp_path)
    add_test_account(settings, "instagram", "devoratechfr")
    log = tmp_path / "calls.jsonl"
    out = tmp_path / "exports"

    async def go():
        async with Client(_params(tmp_path, log)) as client:
            res = await client.call_tool("prospect_list", {})
            assert "No campaign yet" in _text(res)
            res = await client.call_tool("prospect_campaign_save", {"name": "Nails Toulouse"})
            assert res.is_error and "which platform" in _text(res)
            res = await client.call_tool("prospect_campaign_save", {
                "name": "Nails Toulouse", "platform": "instagram", "city": "Toulouse",
                "keywords": ["ongle", "nail"], "hashtags": ["#nailstoulouse"], "tone": "tu"})
            text = _text(res)
            assert not res.is_error, text
            assert "Hashtags: #nailstoulouse" in text and "Ask the user what they offer" in text
            res = await client.call_tool("prospect_campaign_save", {"name": "nails toulouse",
                                                                     "offer": "Site vitrine + réservation, 290 €"})
            assert "Offer: Site vitrine + réservation, 290 €" in _text(res) and "City: Toulouse" in _text(res)

            res = await client.call_tool("prospect_find", {"campaign": "Nails Toulouse", "source": "hashtags", "count": 10})
            text = _text(res)
            assert not res.is_error, text
            assert "3 profiles read and scored, 1 could not be read." in text
            lines = [line for line in text.splitlines() if line.startswith("- **@")]
            assert [line.split("**")[1] for line in lines] == ["@nails_lu", "@nails_ines", "@beauty_big"]
            assert "@devoratechfr" not in text and "nails_private" in text.split("Not read:")[1]

            res = await client.call_tool("prospect_find", {"campaign": "Nails Toulouse", "source": "hashtags"})
            assert "No new account found" in _text(res)  # all known now, the private one included

            res = await client.call_tool("prospect_view", {"handle": "@nails_lu"})
            text = _text(res)
            assert "Link in bio: https://www.fresha.com/a/lu-nails-toulouse (booking, Fresha)" in text
            assert "Campaign offer: Site vitrine + réservation, 290 €" in text and "(none yet)" in text

            msg = ("Salut Lu ! Ton Gel X pastel est super propre. Je suis Kevin (Devora), je fais des sites pour "
                   "les prothésistes de Toulouse, reliés à Fresha. Ça te dirait que je te montre un exemple ? "
                   "Si ce n'est pas pour toi, dis-le moi et je ne te relance pas.")
            res = await client.call_tool("prospect_save_draft", {"handle": "nails_lu", "message": msg})
            assert not res.is_error and "they send it themselves" in _text(res)
            res = await client.call_tool("prospect_save_draft", {"handle": "nails_ines",
                                                                 "message": msg.replace("Lu", "Inès")})
            assert res.is_error and "template" in _text(res)

            res = await client.call_tool("prospect_list", {"status": "drafted"})
            assert "@nails_lu" in _text(res) and "message ready" in _text(res) and "@nails_ines" not in _text(res)

            res = await client.call_tool("prospect_update", {"handle": "nails_lu", "status": "contacted",
                                                             "note": "envoyé à la main"})
            assert "@nails_lu: contacted (note added)." == _text(res)
            res = await client.call_tool("prospect_update", {"handle": "beauty_big", "status": "do_not_contact"})
            assert "never be proposed again" in _text(res)

            res = await client.call_tool("prospect_export", {"folder": str(out)})
            text = _text(res)
            assert "2 prospects exported" in text
            res = await client.call_tool("prospect_find", {"campaign": "Nails Toulouse", "source": "handles",
                                                           "handles": ["https://www.instagram.com/nails_lea/", "@beauty_big"]})
            text = _text(res)
            assert "@nails_lea" in text and "@beauty_big" not in text.split("Notes:")[0]

    anyio.run(go)
    md = next(out.glob("*.md")).read_text(encoding="utf-8")
    assert "Salut Lu ! Ton Gel X pastel" in md and "beauty_big" not in md
    stored = json.loads((tmp_path / "config" / "prospects.json").read_text())
    assert {p["handle"]: p["status"] for p in stored["prospects"]} == {
        "nails_lu": "contacted", "nails_ines": "new", "nails_lea": "new"}
    assert list(stored["do_not_contact"]) == ["instagram:beauty_big"]
    discovery = [c for c in _calls(log) if any("explore/tags" in a for a in c)]
    assert len(discovery) == 2 and all("--cookies" in c for c in discovery)


def test_private_accounts_are_not_read_again_for_a_while(world):
    settings, cookies, _ = world
    clock = [1_800_000_000.0]
    store = pros.ProspectStore(settings, clock=lambda: clock[0])
    store.mark_unreadable("instagram", "nails_private")
    found, _ = pros.discover(_campaign(), "hashtags", cookies, store, 10, me="devoratechfr")
    assert "nails_private" not in [c.handle for c in found]
    clock[0] += 91 * DAY
    store.load()
    found, _ = pros.discover(_campaign(), "hashtags", cookies, store, 10, me="devoratechfr")
    assert "nails_private" in [c.handle for c in found]
