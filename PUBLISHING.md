# Publishing a new version

This is the checklist for releasing Maqamusic from its repository, <https://github.com/riadassoum/maqamusic>. Everything here uses `git` in a terminal, in the project folder.

## 1. Set the version

The version is written in two places, and `build.py` stops if they disagree:

- `manifest.ini`, the line `version`
- `buildVars.py`, the line `addon_version`

If you tested with a newer NVDA, raise `lastTestedNVDAVersion` in both files as well.

## 2. Bring everything up to date

- `CHANGELOG.md`: what is new, what people must know, what was fixed.
- The manual, `doc/en/readme.html` and `doc/ar/readme.html`. If a key has changed, run `python3 tools/keytables.py --write`.
- The Arabic translation, `locale/ar/LC_MESSAGES/nvda.po`. `tools/i18n.py` collects new strings and makes the `.mo` file.
- The audio engine, if anything in `engine/` has changed: run `engine/build.sh`.

## 3. Test

```bash
python3 -m pytest tests
python3 build.py
```

Then install the new `Maqamusic-<version>.nvda-addon` in your own NVDA and play for a few minutes. No test hears what you hear.

The workflow "tests" on GitHub also installs the add-on in real NVDA on Windows. Look at its result under the Actions tab before you go on.

## 4. Commit and push

```bash
git add -A
git commit -m "Version 4.0"
git push
```

## 5. Make the release

Push a tag with the same number as the version:

```bash
git tag v4.0
git push origin v4.0
```

The workflow "build" then builds the engine and the add-on, makes a release with that name, and attaches the `.nvda-addon` to it. When it has finished, open the release on the Releases page and put the entry from the changelog into its description, with the advice about copying plug-ins at the top.

If the workflow is not allowed to make a release, open Settings, Actions, General on GitHub, and check "Workflow permissions".

You can also do it by hand: on the Releases page, choose "Draft a new release" and attach the file that `build.py` made.

## The NVDA add-on store

To offer the version in NVDA's own add-on store, send the address of the released file to the store's repository, following its instructions: <https://github.com/nvaccess/addon-datastore#readme>.
