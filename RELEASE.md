# Onto Memory 0.5.0-rc.7

Use one private Onto journal from two Hermes installations. Each installation
signs in separately. Finish the first setup before starting the second one.
Confirm the existing journal on the second device. If you see a request to
create another space, cancel and check the account and access.

| Installation | Hermes host used for checks | Sign-in |
| --- | --- | --- |
| Community Plugin on Linux or WSL2 | v1.1.2 | Local browser with PKCE S256 |
| VPS Preview | [Experimental host revision](https://github.com/NousResearch/hermes-agent/commit/f31a6ec7d77802592b478fe4f5dc0f29c166eee2) | Device authorization from a private SSH terminal |

Use the [installation guide](https://github.com/hope4b/hermes-onto-memory/blob/v0.5.0-rc.7/README.md) and [privacy guide](https://github.com/hope4b/hermes-onto-memory/blob/v0.5.0-rc.7/onto-memory/README.md).
The same archive serves both installations. The preview requires the specified
host feature. Do not install a patched host for the desktop flow.

## Verify your connection

After setup, start a fresh Hermes chat with the memory toolset enabled.
Ask Hermes to remember a unique fictional callsign. On the second device,
start a new chat and ask for that callsign without including it in the question.
Repeat in the other direction with a different fact. Check the tool results
before relying on a confirmation in conversation.

## Known limitations

- Use separate profiles and separate sign-ins. Copying or moving a profile
  can invalidate the local binding. Keep the original profile for recovery.
- Concurrent first setup can create duplicate spaces.
- Broad questions may miss records. A distinct word from the topic helps.
- In a VPS development test, Codex App Server did not dispatch the memory
  write. The same scenario succeeded with Hermes using codex_responses.
- The manifest declares Hermes >=1.0.8. Compatibility checks for this
  candidate cover only the two hosts listed above.

## Verification scope

On app.ontonet.ru, the desktop installation created a private space and journal.
The VPS installation found and connected to that journal after a separate sign-in.
A fact saved on the desktop was retrieved on the VPS. A second fact saved on the
VPS was recalled on the desktop in a new conversation and matched the hidden
reference. The two installations used the same plugin archive.

## Download

Extract `onto-memory-prod-0.5.0-rc.7.zip` and follow README.md. The ZIP
includes the MIT license, installer and plugin tar. GitHub-generated source
archives are for building from source. See SHA256SUMS for the release assets.

The plugin tar SHA-256 is `4516cf823857a287cb2c3456a053702c968607aefc748815df9cab2bee3467fb`.
