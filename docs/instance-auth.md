# Instance authentication

The Personal Algorithm is a single-owner private application by default.

Hosted Azure deployments delegate **authentication** to Azure Container Apps built-in authentication (Easy Auth) with Microsoft Entra ID. The application performs only the second, deliberately small **authorization** check: the verified Entra principal object ID must equal the configured owner object ID.

## Azure trust boundary

Production uses the platform-provided header:

```text
X-MS-CLIENT-PRINCIPAL-ID
```

Azure Container Apps authentication supplies authenticated principal metadata to the container. The public root, health endpoint and `/s/{slug}` previews may remain anonymous, while private UI routes send unauthenticated browser requests through `/.auth/login/aad` and private API routes fail closed with 401/403.

The application compares the header with the owner ID. Azure Easy Auth authenticates
the session, strips caller-supplied identity headers, and supplies its own authenticated
identity before forwarding a request. Require HTTPS and keep the origin reachable
only through that authenticated ingress. Apply the same header handling and transport
requirements to any additional proxy in the request path. See the
[Azure Container Apps authentication documentation](https://learn.microsoft.com/en-us/azure/container-apps/authentication).

The hosted factory starts only when the platform operator sets
`TPA_TRUSTED_HOST_AUTH=azure-container-apps-easy-auth`. This setting declares the
ingress contract. The app cannot verify it from inside the container or authenticate
the header value itself. Before exposing a revision, the deployment owner must
privately confirm that the origin cannot be reached directly and that an anonymous
or non-owner request with a caller-supplied identity header is denied at ingress
or by the application after platform authentication.

`TPA_OWNER_OBJECT_ID` is the owner's immutable Microsoft Entra directory object ID. Use this instead of an email address, UPN, or display name because those identifiers can change while the directory object remains the same.

## Local development

Tests inject synthetic headers into the composed app to model the platform handoff.
They cover missing identity, a different owner, and the configured owner. The real
ingress and its handling of untrusted headers require the deployment checks above.

## Separation from provider OAuth

Entra authentication controls access to the hosted instance. A separate OAuth
grant authorizes an account at Google, X, GitHub or Spotify. A browser sign-in
may help the owner approve a grant. It gives the server no access by itself.

For [My feeds](ui.md#my-feeds), Edge handles the signed-in session. The
extension requests optional access per provider host and checks only fixed
home pages after a click in the local TPA tab. It does not read cookies,
login fields or messages. The extension submits recognized previews through
the same-origin local endpoint. Hosted instances do not expose that endpoint.

## Scope

Only the owner can create, pin and revoke shares or change the public profile.
The [local launcher](application.md#start-and-verification) trusts a single user's
loopback machine. It ignores supplied identity headers, checks the peer, Host,
Origin and browser fetch metadata, and disables proxy header handling.
For a [configured local provider](application.md#local-social-connections), the
cross-site exception is a top-level GET navigation to the exact loopback
callback with a code and state. OAuth checks expiring, single-use state against
the callback and uses PKCE. The local launcher keeps this state, connections
and tokens in memory for the life of the process.
Do not proxy or publicly expose this development launcher.
