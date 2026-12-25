# Amanah features

The names a donor would use. Report verification results by these names.

| Feature | What exists | How a donor reaches it | What proves it works |
|---|---|---|---|
| Check an appeal | `check-an-appeal.md`: the form, the pipeline and the result card | Home page: paste text, a link or a screenshot, or press an example under the box | `verify.py launch`, then post each example to `/check`; the eval runs 40 appeals through the real pipeline and fails on a wrong code or a crash |
| Give safely | `give-safely.md`: the give button and `/give/<id>` | The button on every result | `verify.py give <run-id>`; the tap count needs a database |
| Forward on WhatsApp | `forward-on-whatsapp.md`: the Twilio webhook and the worker | A WhatsApp message to the sandbox number | `verify.py launch-whatsapp`, then `verify.py whatsapp <run-id>` with a fake Twilio; a real phone needs the sandbox |
| See the counts | `see-the-counts.md`: `/stats` | The Stats link in the top bar | `verify.py stats <run-id>`; real counts need a database |
| App is up | `app-is-up.md`: `/health` | Not a donor page | `verify.py doctor <run-id>` |
