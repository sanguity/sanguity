# Sign in with OIDC

An install can have one OpenID Connect provider, set up by an admin under **Settings → Install → Accounts and sign-in → Sign-in
provider**; the sign-in page then offers **Sign in with** it (the button's name is yours to choose). Nobody is
contacted until it's set up.

1. At the provider, make an app (a client) for Sanguity: OpenID Connect, the authorization code flow, confidential
   (with a client secret) or public (PKCE alone; Sanguity always uses PKCE with S256), ID tokens signed with RS256 or
   ES256. Its **redirect URI** is your Sanguity's sign-in page, exactly as Accounts and sign-in → Sign-in provider shows it:
   `https://health.example.com/login.html` (made from the first address under General → Host, `PUBLIC_ORIGINS`).
2. In Sanguity, give the **issuer** (exactly as the provider shows it), the **client ID** and the **client secret**,
   and press **Test connection**. The secret is kept encrypted and never shown again. Or keep the provider in the
   environment on purpose (`OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` or `OIDC_CLIENT_SECRET_FILE`...: see
   [The server's settings](../README.md#the-servers-settings)), which then wins, shown locked.
3. Each person links their identity under **Settings → You → Sign-in and security → Sign-in provider** (with their
   password, as for adding a passkey), or an admin links one for an account under **Settings → Install →
   Accounts and sign-in**, by its subject (the provider's ID for the person, the `sub` of its ID tokens). No account is made
   automatically: an identity linked to no account is refused.

The provider's sign-in counts as two-factor sign-in when its ID token says so: `amr` saying `mfa`, or naming
methods of two factors (a password and a code or key, say: `pwd` and `otp`; a code sent by email alone, or a password with
a risk check, is one factor), or an `acr` you set under
Sign-in provider. Otherwise Sanguity asks for the account's
own code or passkey after it, where the account has one, as after a password. A sign-in with the provider counts as
having just confirmed it's you (for changes that ask again) only while its ID token's `auth_time` says the provider
signed you in within the last few minutes; a provider that sends no `auth_time` never counts, so there a code or a
passkey confirms it's you.

Logging out of Sanguity doesn't log you out of the provider: its own sign-in stays until you log out there. So that
the next person on a shared browser isn't sent straight back as you, once a browser has signed in to Sanguity (any
way, with a provider set up), every **Sign in with** in it asks the provider to sign its person in again
(`prompt=login`), however the last sign-in ended: **Log out**, expired, signed out for being idle, or signed out by a
change elsewhere. The browser keeps that mark (a cookie, nothing on the server) for the sign-in's length and 30 days
more; a browser's first sign-in here uses the provider's own sign-in as it is. The sign-in page says logging out
doesn't log out of the provider. On a shared device, log out at the provider as well.

**Sign in with OIDC only** turns off passwords and passkeys on their own for every account: everyone signs in with the
provider. It's offered only once your own identity there has signed in, and, unless you have a code or a passkey,
once its ID tokens carry `auth_time` (until they do, your last code or passkey can't be removed while it's on); while it's on the provider's settings can't be changed. Where Sanguity would ask for the password (to confirm it's you, to turn on two-factor sign-in, to
add a passkey), it asks for a code, a passkey or signing in again at the provider instead, and nobody is held at a
password change. If the provider stops working, turn it back on the server:
`docker compose exec app python -m server.manage oidc-only off`.

Examples (`health.example.com` is your Sanguity's address):

- **Authentik:** Applications → Providers → Create → OAuth2/OpenID Provider: client type Confidential, redirect URI
  `https://health.example.com/login.html` (strict), signing key your certificate (RS256). Its issuer is
  `https://auth.example.com/application/o/<application slug>/`, with the last slash. With an MFA stage in its flow,
  its ID tokens say `amr: ["pwd", "mfa"]`.
- **Keycloak:** your realm → Clients → Create client: OpenID Connect, Client authentication on, Standard flow,
  valid redirect URI `https://health.example.com/login.html`; under Advanced, PKCE method S256. The issuer is
  `https://auth.example.com/realms/<realm>`; the secret is under Credentials. Keycloak says two factors with `acr`
  (set up under Authentication → Flows and the realm's ACR to LoA mapping): put that acr value under Sign-in provider.
- **Authelia:** under `identity_providers.oidc.clients` in its configuration:

  ```yaml
  - client_id: sanguity
    client_name: Sanguity
    client_secret: '$pbkdf2-sha512$...'   # the hashed secret; give Sanguity the plain one
    authorization_policy: two_factor
    redirect_uris: ['https://health.example.com/login.html']
    scopes: [openid, email, profile]
    require_pkce: true
    pkce_challenge_method: S256
    token_endpoint_auth_method: client_secret_basic
  ```

  The issuer is Authelia's own address, like `https://auth.example.com`; with `two_factor` its ID tokens say
  `amr` with `mfa`.
- **Google:** Google Cloud console → APIs & Services → Credentials → Create credentials → OAuth client ID, type Web
  application, authorized redirect URI `https://health.example.com/login.html`. The issuer is
  `https://accounts.google.com`; its token endpoint and signing keys are on other hosts (`oauth2.googleapis.com`,
  `www.googleapis.com`), which Sanguity contacts because Google's own discovery document names them, as listed under
  Outside connections. Google's ID tokens don't say whether two factors were used, so the account's own code or
  passkey follows, where it has one; and where they don't say when it signed you in (`auth_time`), its sign-in
  never counts as having just confirmed it's you.
