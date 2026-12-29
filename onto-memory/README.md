# Onto Memory 0.5.0-rc.7 · PROD

This build connects only to **app.ontonet.ru**. It replaces built-in long-term memory
and the user profile in your dedicated Hermes profile. Chat history stays with
Hermes. There is no additional local index, background worker or telemetry.

## Community Plugin

Use official Hermes v1.1.2 in a local Linux desktop terminal. Use a dedicated
profile with any name. Keep its directory private and in place. Copying,
renaming or replacing the profile directory will invalidate its binding.
Install the reviewed package with the Hermes plugin manager. Run `hermes memory setup onto-memory`. Open
the link in a browser on the same computer. Hermes uses the public client
`hermes-onto-memory-pkce`, PKCE S256 and a temporary loopback listener. Let the browser return
to Hermes. Keep the terminal private. Do not share or paste a callback.

## VPS Preview

Use the same package and a separate profile on the tested experimental
Hermes revision f31a6ec7d77802592b478fe4f5dc0f29c166eee2 from PR #154120.
Run `hermes memory setup onto-memory` in a private SSH session. Open the
complete link on your device. Check the code if shown, client `hermes-onto-memory`
and account. There is no tunnel or code entry. On v1.1.2 a headless or SSH
session stops before sign-in. Do not fake session or display settings.

## Consent and privacy

Setup launches the Hermes auth CLI as a subprocess without a shell.
Check the site, account and privileges. OAuth requests openid and profile.
Approval lets this installation obtain one personal key for a calendar year
with all your normal Onto permissions, including background use after browser
sign-out. Hermes stores the public client ID, OAuth grant and installation key
in the active profile. Setup checks UserInfo and the current owner and signs
out of OAuth locally. Revoke the key in Onto account settings. Expiry requires
new consent. If issuance is uncertain, check the account before retrying.

## One account across devices

Sign in separately on every installation. Each profile has its own key and
attention list. Do not copy a profile or a credential. Setup checks the current
account, its available spaces and the identifiers of marked journals. An older
space may require a bounded Core GraphQL lookup of object identifiers, comments
and owning space IDs. A name alone cannot establish a match.

**Connect this private memory?** Check the space and journal and approve to
use the same personal records across devices. For multiple matches choose
a number, then confirm. Enter cancels without creating anything.

**Enable private memory?** If there is no sign of existing memory, approve
only to create one dedicated space and journal. Start the first device before
connecting another. Simultaneous setup across devices can create duplicate
spaces. A missing journal, conflicting catalogs or uncertain response stops
setup. Restore access and repeat setup in the original profile. Never remove
the creation markers. Contact the operator if setup remains unresolved.

Either personal memory approval allows automatic storage of personal facts, even without
an explicit request each time. Enter leaves personal memory off. The access
key stays installed. Previously selected destinations are kept. The plugin
checks ownership, membership and invitations before use. Never share this
space. Changing access can expose existing records. Client checks cannot
enforce permanent privacy or prevent simultaneous sharing.

Run `hermes onto-memory personal show` to inspect the binding. Use
`hermes onto-memory personal clear` to disconnect personal memory. This keeps
the remote data and key. Restart your conversation after changing settings.
If setup is interrupted, repeat the setup command in the same profile.
Do not remove the profile, change the creation markers or recreate the space.
If the result stays uncertain, stop and ask the operator to reconcile it.
Use `hermes onto-memory personal resolve` only after checking an uncertain
fact write in Onto. Never retry a write blindly.

HTTPS requests use app.ontonet.ru for OAuth, identity, the annual key, the MCP space
catalog, membership and invitation checks, provisioning, snapshots, journal
verification, record writes and search. Profile state contains identifiers,
operation markers, the expiry and binding checks. The provider can include
a snapshot and full matching memories in your model context. Search covers
the entire personal space. The tools are `onto_remember` and `onto_recall`.
Manage attention separately with `hermes onto-memory attention show` or
`/onto показать`. Attention never authorizes personal writes to team spaces.
