// Keycloak login for the demo page: Authorization Code + PKCE with a public client (no secret in the browser).
// When the API runs with AUTH_MODE=disabled this is a pass-through and the page behaves as before.
const demoAuth = (() => {
  const TOKENS_KEY = "insurance-genai-demo-tokens";
  const PENDING_KEY = "insurance-genai-demo-pkce";
  const REFRESH_MARGIN_MS = 30_000;
  let config = { mode: "disabled" };
  let tokens = null;

  const base64Url = (bytes) =>
    btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  const randomString = () => base64Url(crypto.getRandomValues(new Uint8Array(32)));
  const redirectUri = () => `${window.location.origin}/demo`;
  const endpoint = (name) => `${config.issuer}/protocol/openid-connect/${name}`;

  function storeTokens(payload) {
    tokens = payload ? { ...payload, expires_at: Date.now() + payload.expires_in * 1000 } : null;
    try {
      if (tokens) {
        sessionStorage.setItem(TOKENS_KEY, JSON.stringify(tokens));
      } else {
        sessionStorage.removeItem(TOKENS_KEY);
      }
    } catch {
      // storage blocked: tokens live in memory for this page only
    }
  }

  function loadTokens() {
    try {
      tokens = JSON.parse(sessionStorage.getItem(TOKENS_KEY) || "null");
    } catch {
      tokens = null;
    }
  }

  async function login() {
    const verifier = randomString();
    const stateValue = randomString();
    sessionStorage.setItem(PENDING_KEY, JSON.stringify({ verifier, state: stateValue }));
    const challenge = base64Url(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)));
    const params = new URLSearchParams({
      response_type: "code",
      client_id: config.client_id,
      redirect_uri: redirectUri(),
      scope: "openid",
      state: stateValue,
      code_challenge: challenge,
      code_challenge_method: "S256",
    });
    window.location.assign(`${endpoint("auth")}?${params}`);
    return new Promise(() => {}); // the page is navigating away
  }

  async function requestTokens(body) {
    const response = await fetch(endpoint("token"), {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ client_id: config.client_id, ...body }),
    });
    if (!response.ok) {
      throw new Error(`token request failed (${response.status})`);
    }
    storeTokens(await response.json());
  }

  async function completeLoginRedirect() {
    const params = new URLSearchParams(window.location.search);
    const code = params.get("code");
    if (!code) {
      return;
    }
    const pending = JSON.parse(sessionStorage.getItem(PENDING_KEY) || "null");
    sessionStorage.removeItem(PENDING_KEY);
    window.history.replaceState(null, "", window.location.pathname);
    if (!pending || params.get("state") !== pending.state) {
      throw new Error("login state mismatch");
    }
    await requestTokens({
      grant_type: "authorization_code",
      code,
      redirect_uri: redirectUri(),
      code_verifier: pending.verifier,
    });
  }

  async function accessToken() {
    if (tokens && tokens.expires_at - Date.now() > REFRESH_MARGIN_MS) {
      return tokens.access_token;
    }
    if (tokens?.refresh_token) {
      try {
        await requestTokens({ grant_type: "refresh_token", refresh_token: tokens.refresh_token });
        return tokens.access_token;
      } catch {
        storeTokens(null);
      }
    }
    return login();
  }

  async function authFetch(url, options = {}) {
    if (config.mode !== "keycloak") {
      return fetch(url, options);
    }
    const headers = new Headers(options.headers || {});
    headers.set("Authorization", `Bearer ${await accessToken()}`);
    const response = await fetch(url, { ...options, headers });
    if (response.status === 401) {
      storeTokens(null);
      return login();
    }
    return response;
  }

  function logout() {
    const idToken = tokens?.id_token;
    storeTokens(null);
    const params = new URLSearchParams({ client_id: config.client_id, post_logout_redirect_uri: redirectUri() });
    if (idToken) {
      params.set("id_token_hint", idToken);
    }
    window.location.assign(`${endpoint("logout")}?${params}`);
  }

  const ready = (async () => {
    const response = await fetch("/demo/auth-config.json");
    config = response.ok ? await response.json() : { mode: "disabled" };
    if (config.mode !== "keycloak") {
      return;
    }
    loadTokens();
    await completeLoginRedirect();
    await accessToken();
    const logoutButton = document.getElementById("logoutButton");
    if (logoutButton) {
      logoutButton.hidden = false;
      logoutButton.addEventListener("click", logout);
    }
  })();

  return { ready, fetch: authFetch, logout };
})();
