import { useState } from "react";
import { type User, signIn } from "./api";

/** Sign-in page, shown when the API requires a session (auth.required in config/settings.yaml). */
export function SignIn({ onSignedIn }: { onSignedIn: (user: User) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onSignedIn(await signIn(username.trim().toLowerCase(), password));
    } catch (err) {
      setError((err as Error).message);
      setPassword("");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="signin-page">
      <form className="signin" onSubmit={submit}>
        <div className="brand"><span className="logo" aria-hidden>◆</span> Enterprise AI Assistant</div>
        <h1>Sign in</h1>
        <label>
          Username
          <input autoFocus autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} />
        </label>
        <label>
          Password
          <input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
        </label>
        {error && <p className="note error">{error}</p>}
        <button type="submit" disabled={busy || !username.trim() || !password}>{busy ? "Signing in…" : "Sign in"}</button>
        <p className="hint">
          Roles: <b>developer</b> asks and requests changes, <b>data</b> also sees rows from the sample database,
          <b> approver</b> approves changes. Accounts are created by an administrator with <code>eai users</code>.
        </p>
      </form>
    </div>
  );
}
