import { useState } from "react";
import { ApiError, login } from "./api";
import type { Role, SessionInfo } from "./types";

// The seeded demo roster (src/auth.py DEMO_USERS). Display only: the server
// decides who exists and what each role may do. Okta OIDC (RC1-716) replaces
// this screen and disables demo login whenever Okta is configured.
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

interface LoginProps {
  notice: string | null;
  onLogin: (session: SessionInfo) => void;
}

export default function Login({ notice, onLogin }: LoginProps) {
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState<string | null>(null);

  const handleLogin = (userId: string) => {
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
      <div className="login-demo-note" role="note">
        <strong>Demo mode.</strong> Log in as a seeded demo user (no
        password). Demo login is disabled automatically once Okta OIDC
        (RC1-716) is configured.
      </div>
      {notice && <p className="login-notice">{notice}</p>}
      {error && (
        <p className="login-error" role="alert">
          {error}
        </p>
      )}
      <ul className="login-users">
        {DEMO_USERS.map((user) => (
          <li key={user.id}>
            <button
              className="login-user"
              onClick={() => handleLogin(user.id)}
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
    </div>
  );
}
