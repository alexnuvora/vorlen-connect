"""Truthful readiness presentation for existing shared approval-only sender."""
import pathlib,sys
root=pathlib.Path(sys.argv[1])
def replace(s,a,b):
    if s.count(a)!=1:raise RuntimeError('unexpected pinned native source')
    return s.replace(a,b)
p=root/'dashboard.py';s=p.read_text()
s=replace(s,'@app.get("/api/setup-status")\nasync def get_setup_status():','''async def _vorlen_managed_mail():
    """This install uses a real separately bounded mail worker, not local .env SMTP."""
    try:
        from vorlen_dot_bridge.mailbridge import config_guard, health
        from sellbird.config import load_config
        c=load_config(str(_resolve_config_file()))
        managed=config_guard(c)
        if managed:
            h=await health()
            return True, bool(h.get("ready"))
    except Exception:
        pass
    return False, False


@app.get("/api/setup-status")
async def get_setup_status():''')
s=replace(s,'    env_exists = ENV_FILE.exists() and bool(env_vars)\n    checks.append({\n        "id": "env_file", "label": "Add your keys",','''    managed_mail, shared_ready = await _vorlen_managed_mail()
    env_exists = (ENV_FILE.exists() and bool(env_vars)) or shared_ready
    checks.append({
        "id": "env_file", "label": "Secure shared mailbox credentials" if managed_mail else "Add your keys",''')
s=replace(s,'        provider_done = _has("SMTP_HOST", "SMTP_USERNAME", "SMTP_PASSWORD")\n        provider_help = "Enter your SMTP host, username, and password in Sending and keys."','''        provider_done = shared_ready if managed_mail else _has("SMTP_HOST", "SMTP_USERNAME", "SMTP_PASSWORD")
        provider_help = ("Verified shared IONOS worker; one inbox for both brands, sends only reviewed messages."
                         if managed_mail else "Enter your SMTP host, username, and password in Sending and keys.")''')
s=replace(s,'        "id": "verifier", "label": "Add a key for checking addresses",\n        "done": verifier_set,\n        "required": True,\n        "help": "Add a Reoon (free 600/mo), ZeroBounce, or Hunter key in Sending and keys. "\n                "Without one, found emails stay \'guess\' and are never sent.",','''        "id": "verifier", "label": "Optional external address verifier" if managed_mail else "Add a key for checking addresses",
        "done": verifier_set,
        "required": not managed_mail,
        "help": ("No guessed emails: Dot uses only verified, requested or opted-in contact routes. Add a separate free verifier for native automated address checks."
                 if managed_mail else "Add a Reoon (free 600/mo), ZeroBounce, or Hunter key. Without one, found emails stay 'guess' and are never sent."),''')
s=replace(s,'        "required": provider != "instantly",','        "required": provider != "instantly" and not managed_mail,')
s=replace(s,'        "help": ("A new mailbox needs 2-4 weeks of warmup before cold email, and warmup "\n                 "keeps it out of spam after that. We recommend TrulyInbox: connect it and "\n                 "Sellbird shows whether your mailbox is warmed."),','''        "help": ("Existing shared mailbox, low-volume approval-only sends to requested/consented contacts. No external warmup service connected."
                 if managed_mail else "A new mailbox needs 2-4 weeks of warmup before cold email. Connect a warmup service if you choose."),''')
s=replace(s,'    # Where each step is fixed: the screen, and the field to start in.','''    if managed_mail:
        try:
            dot_policy = await state.get_setting("vorlen_research_policy")
            agent_enabled = (await state.get_setting(AGENT_ACCESS_KEY) or "") != "off"
        except Exception:
            dot_policy, agent_enabled = "", False
        checks.append({"id":"vorlen_dot","label":"Dot AI research and approval workflow",
                       "done":bool(agent_enabled and dot_policy=="dot_curated_verified_public_evidence"),
                       "required":True,
                       "help":"Dot researches and drafts in the daily queue; the separate native Codex loop is deliberately off."})

    # Where each step is fixed: the screen, and the field to start in.''')
s=replace(s,'    # Gmail is authorized once sellbird gmail auth has stored a token file.','''    managed_mail, shared_ready = await _vorlen_managed_mail()
    if managed_mail:
        env_vars.update({"SMTP_HOST":"smtp.ionos.co.uk","SMTP_PORT":"465","SMTP_USERNAME":"hello@vorlen.co.uk",
                         "IMAP_HOST":"imap.ionos.co.uk","IMAP_PORT":"993","IMAP_USERNAME":"hello@vorlen.co.uk"})
    # Gmail is authorized once sellbird gmail auth has stored a token file.''')
s=replace(s,'"smtp_password_set": is_set("SMTP_PASSWORD"),','"smtp_password_set": shared_ready if managed_mail else is_set("SMTP_PASSWORD"),')
s=replace(s,'"imap_password_set": is_set("IMAP_PASSWORD"),','"imap_password_set": shared_ready if managed_mail else is_set("IMAP_PASSWORD"),')
s=replace(s,'        brain = await _brain_status()\n        if brain.get("status") == "paused":','''        managed_mail, shared_ready = await _vorlen_managed_mail()
        brain = {} if managed_mail else await _brain_status()
        if managed_mail:
            items.append({"key":"vorlen-dot", "tone":"good" if shared_ready else "warn",
                          "title":"Dot AI research and approval-only delivery" if shared_ready else "Shared mailbox needs attention",
                          "detail":"Dot prepares researched opportunities daily. Approve exact messages in your chat; native Codex heartbeat is intentionally off. Maximum five approved attempts a day across both brands.",
                          "action":"Review signals","tab":"signals"})
        if brain.get("status") == "paused":''')
p.write_text(s)
p=root/'inbox_routes.py';s=p.read_text()
s=replace(s,'    paused = await store.get_setting("sending_paused") or ""\n    return {\n        "inboxes": out,','''    paused = await store.get_setting("sending_paused") or ""
    try:
        from sellbird.dashboard import _vorlen_managed_mail
        managed, healthy = await _vorlen_managed_mail()
        if managed:
            for row in out:
                if row["main"]:
                    row.update(state="paused" if paused or row.get("paused_reason") else "sending" if healthy else "not_connected",
                               cold_cap=5, connect_hint="Shared IONOS mailbox; five approved attempts per day total across both brands. No autopilot.")
    except Exception:
        pass
    return {
        "inboxes": out,''')
p.write_text(s)
p=root/'signals.py';s=p.read_text()
s=replace(s,'"label": "Running Google Ads",\n        "description": "Google Ads tag on the site. They are spending on acquisition TODAY. Strong budget signal.",','"label": "Google Ads tracking tag detected",\n        "description": "A tag suggests measurement was installed. It does not prove current campaigns, spend or budget.",')
s=replace(s,'"label": "Running Meta/Facebook Ads",\n        "description": "Meta Pixel on the site. Actively spending on paid social.",','"label": "Meta tracking pixel detected",\n        "description": "A pixel suggests measurement was installed. Check current ads separately; it does not prove active spending.",')
s=replace(s,'"description": "robots.txt blocks AI crawlers. They\'ll be invisible in AI search answers.",','"description": "Robots rules restrict some crawlers. Verify the exact policy and impact; this does not prove invisibility in search answers.",')
p.write_text(s)
print("NATIVE_READYNESS_PATCH=1")
