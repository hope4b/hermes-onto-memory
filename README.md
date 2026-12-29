# Onto Memory for Hermes

One Linux plugin connects a dedicated Hermes profile to your private Onto journal.
Use desktop sign-in with Hermes v1.1.2 or the experimental [VPS Preview host](https://github.com/NousResearch/hermes-agent/commit/f31a6ec7d77802592b478fe4f5dc0f29c166eee2).
Read the [access, privacy and recovery guide](onto-memory/README.md) before installing.
This release candidate connects to **app.ontonet.ru**. Both installation paths were tested
against production with separate profiles and one shared personal journal.
The Community Plugin is available for manual installation. Catalog listing is pending.

## Install a reviewed release archive

Use a private terminal, Git, Python 3 and the chosen Hermes on PATH. Start with a
fresh, dedicated profile. Choose your own directory name. Use that same
HERMES_HOME whenever running Hermes. Setup disables built-in memory and the
user profile there. Avoid exported Onto secrets and never copy a profile.
Download and extract the [rc.7 ZIP](https://github.com/hope4b/hermes-onto-memory/releases/tag/v0.5.0-rc.7).
Run these commands from the extracted directory. Choose a new profile directory
and stop if it already exists.

```sh
set -e
EXPECTED_SHA256=4516cf823857a287cb2c3456a053702c968607aefc748815df9cab2bee3467fb
export HERMES_HOME="$HOME/.hermes-journey"
mkdir -m 700 "$HERMES_HOME"
python3 -IB install.py dist/onto-memory-prod-0.5.0-rc.7.tar --sha256 "$EXPECTED_SHA256"
hermes memory setup onto-memory
hermes onto-memory personal show
```

The helper installs a temporary Git checkout via the Hermes plugin manager.
It has no update remote. Review future updates and retain the original profile.
The browser asks for one year of access. The terminal separately asks
whether to attach or create private memory. Declining private memory keeps
the key. No manual key entry or automatic renewal. For an expired key run
setup again in the same profile and approve access anew. For a revoked key
confirm revocation in Onto before agreeing to replacement. Finish setup on
one device before connecting another. Each device signs in independently.

## Maintainer checks

Run `python3 -IB build.py` in a clean checkout. Only the 13 named files inside
`onto-memory/` enter the deterministic tar. In each Hermes virtual environment
with a disposable HOME and HERMES_HOME run the following checks.

```sh
hermes plugins validate ./onto-memory
hermes plugins doctor --ci ./onto-memory
python -IB check.py release
```

Use `device` instead of `release` for the preview revision. The check mocks
key issuance and storage. Doctor warns about two tools absent from direct
registrations. The provider exposes both through get_tool_schemas(), verified
by check.py and the Hermes validation probe. The manifest floor is inherited
from the earlier package. This candidate was checked on the two hosts above.

Keep catalog.yaml.in outside the plugin. After release approval replace its
placeholder with the publicly reachable 40-character commit, then run upstream
catalog CI.

[Release notes and compatibility](RELEASE.md)

## License

[MIT](LICENSE). Include the license with redistributed copies. The release ZIP bundles the license, installer, plugin archive and checksum. Extract it before following the installation steps above.
