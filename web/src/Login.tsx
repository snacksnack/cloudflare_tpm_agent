import { useEffect, useState } from "react";
import { ApiError, fetchAuthMode, login } from "./api";
import type { AuthModeInfo, Role, SessionInfo } from "./types";

// The seeded demo roster (src/auth.py DEMO_USERS). Display only: the server
// decides who exists and what each role may do. Shown only when the server
// reports demo mode (no Okta configuration, local host); with Okta OIDC
// configured (RC1-716) the server disables demo login and this screen offers
// the Okta sign-in instead.
const DEMO_USERS: { id: string; name: string; role: Role; blurb: string }[] = [
  {
    id: "demo-viewer",
    name: "Demo Viewer",
    role: "viewer",
    blurb: "Ask questions; read program data, history, and scenarios",
  },
  {
    id: "demo-planner",
    name: "Demo Planner",
    role: "planner",
    blurb: "Viewer, plus create scenarios and change proposals",
  },
  {
    id: "demo-approver",
    name: "Demo Approver",
    role: "approver",
    blurb: "Planner, plus apply or reject proposals",
  },
];

// Short error codes the Okta callback may redirect back with
// (?auth_error=...). Codes only - no claim or configuration values ride in
// the URL.
const AUTH_ERRORS: Record<string, string> = {
  okta_refused: "Okta refused the sign-in (cancelled or not permitted).",
  invalid_transaction:
    "The sign-in attempt expired or didn't match this browser. Try again.",
  token_exchange_failed:
    "Okta sign-in failed while exchanging the authorization code. Try again.",
  invalid_id_token: "Okta returned an identity token that failed validation.",
  no_role_assigned:
    "This Okta account has no Program Copilot role: ask an admin to add you to one of the copilot groups.",
};

function consumeAuthError(): string | null {
  const params = new URLSearchParams(window.location.search);
  const code = params.get("auth_error");
  if (!code) return null;
  params.delete("auth_error");
  const query = params.toString();
  window.history.replaceState(
    null,
    "",
    `${window.location.pathname}${query ? `?${query}` : ""}`,
  );
  return AUTH_ERRORS[code] ?? `Sign-in failed (${code}).`;
}

interface LoginProps {
  notice: string | null;
  onLogin: (session: SessionInfo) => void;
}

export default function Login({ notice, onLogin }: LoginProps) {
  const [mode, setMode] = useState<AuthModeInfo | null>(null);
  const [error, setError] = useState<string | null>(() => consumeAuthError());
  const [pending, setPending] = useState<string | null>(null);

  useEffect(() => {
    fetchAuthMode()
      .then(setMode)
      .catch((err: unknown) => {
        setMode(null);
        setError(err instanceof ApiError ? err.message : String(err));
      });
  }, []);

  const handleDemoLogin = (userId: string) => {
    setPending(userId);
    setError(null);
    login(userId)
      .then(onLogin)
      .catch((err: unknown) => {
        setError(err instanceof ApiError ? err.message : String(err));
      })
      .finally(() => setPending(null));
  };

  return (
    <div className="login">
      <h1>Program Copilot</h1>
      <p className="login-tagline">
        Ask about program status, dependencies, and schedule what-ifs -
        grounded in program data with citations. Every change is a reviewed
        proposal, never a silent edit.
      </p>
      {mode?.mode === "demo" && (
        <div className="login-demo-note" role="note">
          <strong>Demo mode.</strong> Log in as a seeded demo user (no
          password). Demo login works only in local development and is
          disabled automatically once Okta OIDC is configured.
        </div>
      )}
      {notice && <p className="login-notice">{notice}</p>}
      {error && (
        <p className="login-error" role="alert">
          {error}
        </p>
      )}
      {mode === null && !error && (
        <p className="login-notice">Checking sign-in configuration…</p>
      )}
      {mode?.mode === "okta" && (
        <button
          className="login-user login-okta"
          onClick={() => window.location.assign("/api/auth/okta/login")}
        >
          <span className="login-user-name">Sign in with Okta</span>
          <span className="login-user-blurb">
            Your role (viewer, planner, or approver) comes from your Okta
            groups; the server enforces it on every request.
          </span>
        </button>
      )}
      {mode?.mode === "demo" && (
        <ul className="login-users">
          {DEMO_USERS.map((user) => (
            <li key={user.id}>
              <button
                className="login-user"
                onClick={() => handleDemoLogin(user.id)}
                disabled={pending !== null}
              >
                <span className="login-user-name">
                  {user.name}
                  <span className={`badge badge-role badge-role-${user.role}`}>
                    {user.role}
                  </span>
                </span>
                <span className="login-user-blurb">{user.blurb}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {(mode?.mode === "misconfigured" || mode?.mode === "disabled") && (
        <p className="login-error" role="alert">
          {mode.detail}
        </p>
      )}
    </div>
  );
}
