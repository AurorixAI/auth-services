# Uzbek phrases of the server (UZ-С1) — one page

**What it does.** With `ALGO_UZ_TEXTS=1` the modules of `src/` that have Cyrillic are processed when they load (like `assert` in pytest): every f-string, `.format`, `+`, `+=` on a
name, `join`, string method and `cap_first` returns THE SAME Russian string as before and, in a request with `X-Lang: uz`, also writes «Russian string → Uzbek string» (or
«→ no translation») into the list of that request. At the exit (`outgoing.py`) the fields of kind `text` are looked up in that list EXACTLY. Nothing is guessed. Not found → Russian.
**Russian is the work, Uzbek is the decoration:** the Uzbek side never changes a calculation, a record, a status or the Russian answer; doubt → the whole Russian text.
No variable → nothing runs and `src/core/uz` is not even imported.

**Add a phrase.** Find it with `PYTHONPATH=. python scripts/uz_extract.py -v` (or `scripts/uz_check.py -v`: «no entry for …»). Add to `uz.json`:
`{"ru": "Долг {0}", "uz": "{0} qarz", "places": ["auth/payments_texts.py:debt_text"]}` — `{0}`, `{1}` in the order of the f-string; a phrase built in two or more functions needs `ctx`
(= the place; one entry per place) or `same: true`; a template with two or more substitutions needs `sample` {args (different), ru, uz} and `read_by` (two or more different names).
A person's text (a name, a group, a comment) is never in the dictionary: it goes in as it is. Words of the glossary: `artifacts/analysis/UZ_GLOSSARY.md`.

**Add a twin** (a phrase whose Uzbek word order differs: sums, dates, «Оплачено до …»). In `phrases.py`: `@uz_twin("payments_texts.money", fp="…")` over a function with the SAME arguments that
returns the Uzbek string; `fp` is the fingerprint of the Russian function (`python scripts/uz_check.py` prints the right one when it differs). The Russian function changed → the guard is red
until the twin is looked at. A twin takes plain values only (numbers, strings, dates, lists of them); a session, an iterator, an ORM object → no pair.

**Guard red.** `PYTHONPATH=. python scripts/uz_check.py` names the place and what to do (a place not in the code, a missing `sample` / `ctx`, different `{n}`, Cyrillic in `uz`, a field of the
answers without a kind in `fields.json`, a twin that went stale). A phrase of the code without an entry is an ERROR (С2): write the entry, build it by a twin (a function with a twin covers the phrases inside it), or, if the text must stay Russian (the console of the team, the requests of the Russian site), name the place in `russian_only.json` with the reason (a place that is gone from the code is an error too). A warning is a number (`%`, `*`, cuts of a text that nobody replaces). A request to `/api/v1/platform/*` stays Russian whatever `X-Lang` says.
The shadow run: `pytest -p tests.uz_shadow <files>` (Uzbek for every request, a fake translation; the answers do not change) prints what is not recognised, by field.

**Switch it off on a server.** (1) nginx stops passing `X-Lang` to the service + reload: every answer is Russian within seconds. nginx passes every header of the client on by itself, so the header is
removed with this exact line inside each `location` that has `proxy_pass http://$preview_auth;` (on prod `proxy_pass http://auth…;`): `proxy_set_header X-Lang "";` (an empty value means «the header is not
passed»). In `algo-infrastructure-uz/nginx/conf.d/preview.conf` (read, do not change here; the file of stage) these are: `/api/v1/public/`, `/api/v1/auth/diagnostic/…`, `^/api/v1/auth/(password-links|invite|email-change|diagnostic)/`,
`…/support/tickets/…/attachments`, `^/api/v1/auth/(login|password/forgot|apply)/?$`, `…/org/import/(preview|commit)`, the export/template location, `/api/v1/auth/` (the main one) and the same locations of the other server blocks of the file
(`/api/v1/platform/` is Russian anyway). The locations that proxy to exam, diagnostic or landing do not reach this service and need nothing. Check: `curl -H 'X-Lang: uz' …` gives Russian text.
(2) Remove `ALGO_UZ_TEXTS` and recreate the container: the source code runs as it is.
**A broken file of the layer never stops the service.** At start the layer reads and checks `uz.json`, `fields.json`, `keep.json`, `russian_only.json`; a missing file, a file that is not JSON or has the wrong shape,
an entry that is not an object: ONE line `ERROR uz_off why=…` in the journal, `ALGO_UZ_TEXTS` becomes `0` in the process, the service starts and speaks Russian (migrations and `bootstrap` too). The same files make the guard
(`scripts/uz_check.py`) red. A module the processing cannot handle runs as its source, with the same line (`why=the module … is loaded as it is`). `ALGO_UZ_DIR` names another folder with the four files (the tests use it).
**Numbers.** The guard compares the numbers (digits with a minus or a percent, and the months) of `ru` and `uz` of every entry; a right difference («60 минут» → «bir soat») is written as `numbers_ok: "the reason"` in the entry (the
reason is a sentence). **Fingerprints** of twins cover the Russian function, the functions of `src` it calls and the literal tables it reads: after a change run `PYTHONPATH=. python scripts/uz_fp.py` (names the twins), look at each,
then `--write`.
Journal of skips: logger `algo.uz`, line `uz_skip place= why= route= field=`; `why=data_field` = a sentence this request translated went out Russian because its field is `data` in `fields.json` (give the route a rule); the TEXT of a phrase (names and sums) only where `ALGO_UZ_LOG_TEXT=1` or
`APP_ENV` is `testing` / `development` — on stage the compose file sets the variable (stage and prod are both `APP_ENV=staging`).

**Phrases that lie in the database (UZ-С3 А).** A request that writes (POST/PUT/PATCH/DELETE) keeps the list of pairs in ANY language (the answer of a Russian request goes out untouched). Just before a row of `org_money_audit`
or a receipt snapshot is written, `src/core/uz/frozen.py:attach` adds `uz_pairs = {Russian: Uzbek}` to its JSON for the strings that lie in it (32 KB at most, the pair of the main `text` first, «no translation» never written).
`strip` takes the key out of every answer that hands such a JSON over (`uz_pairs.read`: settings history, rules history, payroll history); `remember` puts the frozen pairs into the LOWEST layer of an Uzbek request (after the list,
the permanent pairs and the constants; the first wins). Remove a wrong frozen translation: delete the key `uz_pairs` of that record. A sentence the server wrote into a column (`reason`, `comment`, …) is recognised by `stored.read`
(strict patterns over the functions of `src/auth/stored_texts.py`, the endings are constants of that file, the placeholders «Отмена подтверждена» … are a closed set) and gets its pair by the SAME Russian function; the fields of the
kind `pair` of `fields.json` are looked up in nothing else (never among the constants: a person's words stay his). Without `ALGO_UZ_TEXTS` none of this reads or writes anything.

**A glue of parts** (`f"{n} {word}"`, `"…" + tail`, `join`) keeps its pair only where the joint is safe (`runtime.joint_is_safe`); otherwise the whole sentence goes out Russian and only the journal says so. Write a
sentence as ONE template or ONE function (then give it an entry or a twin). `scripts/uz_glue.py` (part of `uz_check.py`) reads the source and is red for a new unsafe joint; `glue_ok.json` explains the places where nobody
sees a Russian sentence - add an item only after calling the function with the real dictionary. What matters is the FINAL field of the answer: an inner refused glue is harmless when the caller has a twin.
Names of people and groups are data: `" ".join(name.split())` is treated as one text, the functions that build a key of a name are in `rewrite.DATA_FUNCTIONS`. In `fields.json` a name with a dot (`issued.title`) is `parent.key` on every route.
What the guard does NOT see (it reads the source, not the values): a phrase handed over as a parameter, `%`, `.format` of a template without Russian words, `+=` to a field of an object, a word taken from a loop, a table of words with a name in small letters, a method `self.words()`, a `join` over a space or over nothing. A text cut from another (`body[:-1] + "…"`) loses its pair too: write two whole sentences.
A text that stands alone in an answer has ONE translation (it is found by its words); `PARTS_WITH_TWO` in `scripts/uz_check.py` lists the words that live only inside a phrase. The parameters of a twin have the names of its function.
