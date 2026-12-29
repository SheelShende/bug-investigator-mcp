import { useEffect, useState } from "react";
import {
  X,
  Bug,
  Mail,
  KeyRound,
  Eye,
  EyeOff,
  ShieldCheck,
  AlertCircle,
  CheckCircle2,
  Loader2,
  LogIn,
  UserPlus,
} from "lucide-react";
import { supabase } from "../lib/supabase";

export default function AuthModal({ open, onClose }) {
  const [mode, setMode] = useState("signin"); // "signin" | "signup"
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    setMode("signin");
    setPassword("");
    setShowPassword(false);
    setError("");
    setNotice("");
    setBusy(false);
  }, [open]);

  if (!open || !supabase) return null;

  const switchMode = (nextMode) => {
    if (nextMode === mode || busy) return;
    setMode(nextMode);
    setError("");
    setNotice("");
  };

  async function handleSubmit(e) {
    e.preventDefault();
    setError("");
    setNotice("");
    setBusy(true);

    const cleanEmail = email.trim();

    try {
      if (mode === "signin") {
        const { error: err } = await supabase.auth.signInWithPassword({
          email: cleanEmail,
          password,
        });
        if (err) throw err;
        onClose();
      } else {
        const { data, error: err } = await supabase.auth.signUp({
          email: cleanEmail,
          password,
          options: { emailRedirectTo: window.location.origin },
        });
        if (err) throw err;
        if (data.session) {
          onClose();
        } else {
          setNotice("Account created. Check your inbox to confirm your email, then sign in.");
          setPassword("");
        }
      }
    } catch (err) {
      setError(err.message || "Authentication failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      className="modal-backdrop"
      onClick={() => {
        if (!busy) onClose();
      }}
      role="dialog"
      aria-modal="true"
      aria-labelledby="auth-modal-title"
    >
      <div className="modal-card auth-modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <div className="modal-title auth-title-wrap">
            <span className="brand-mark auth-brand-mark">
              <Bug size={14} />
            </span>
            <div className="auth-heading-stack">
              <strong id="auth-modal-title">
                {mode === "signin" ? "Sign in to Bug Investigator" : "Create your account"}
              </strong>
              <span className="modal-sub">
                {mode === "signin"
                  ? "Access your encrypted cloud project vault"
                  : "Connect private repos with isolated read-only MCP"}
              </span>
            </div>
          </div>
          <button
            type="button"
            className="icon-btn"
            onClick={onClose}
            disabled={busy}
            aria-label="Close"
          >
            <X size={15} />
          </button>
        </div>

        <form className="connect-form auth-form" onSubmit={handleSubmit}>
          <div className="auth-tabs" role="tablist" aria-label="Authentication mode">
            <button
              type="button"
              role="tab"
              aria-selected={mode === "signin"}
              className={`auth-tab ${mode === "signin" ? "active" : ""}`}
              onClick={() => switchMode("signin")}
              disabled={busy}
            >
              <LogIn size={13} />
              <span>Sign In</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === "signup"}
              className={`auth-tab ${mode === "signup" ? "active" : ""}`}
              onClick={() => switchMode("signup")}
              disabled={busy}
            >
              <UserPlus size={13} />
              <span>Create Account</span>
            </button>
          </div>

          {error && (
            <div className="form-error" role="alert">
              <AlertCircle size={14} />
              <span>{error}</span>
            </div>
          )}

          {notice && (
            <div className="auth-notice" role="status">
              <CheckCircle2 size={14} />
              <span>{notice}</span>
            </div>
          )}

          <label className="field">
            <span>Email</span>
            <div className="auth-input-wrap">
              <Mail size={14} className="auth-input-icon" aria-hidden="true" />
              <input
                type="email"
                required
                autoFocus
                autoComplete="email"
                placeholder="you@example.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                disabled={busy}
              />
            </div>
          </label>

          <label className="field">
            <span>Password</span>
            <div className="auth-input-wrap has-toggle">
              <KeyRound size={14} className="auth-input-icon" aria-hidden="true" />
              <input
                type={showPassword ? "text" : "password"}
                required
                minLength={mode === "signup" ? 6 : undefined}
                autoComplete={mode === "signin" ? "current-password" : "new-password"}
                placeholder={mode === "signin" ? "Enter your password" : "Minimum 6 characters"}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                disabled={busy}
              />
              <button
                type="button"
                className="auth-pw-toggle"
                onClick={() => setShowPassword((v) => !v)}
                tabIndex={-1}
                aria-label={showPassword ? "Hide password" : "Show password"}
              >
                {showPassword ? <EyeOff size={14} /> : <Eye size={14} />}
              </button>
            </div>
            {mode === "signup" && (
              <span className="field-hint">
                At least 6 characters. If email confirmation is enabled, verify your inbox before
                signing in.
              </span>
            )}
          </label>

          <button type="submit" className="primary-sm-btn auth-submit" disabled={busy}>
            {busy ? (
              <Loader2 size={14} className="spin" />
            ) : mode === "signin" ? (
              <LogIn size={14} />
            ) : (
              <UserPlus size={14} />
            )}
            <span>
              {busy
                ? mode === "signin"
                  ? "Signing in..."
                  : "Creating account..."
                : mode === "signin"
                ? "Sign In"
                : "Create Account"}
            </span>
          </button>

          <div className="auth-security-strip">
            <div className="auth-security-badge">
              <ShieldCheck size={12} />
              <span>FERNET-ENCRYPTED VAULT</span>
            </div>
            <span className="auth-security-copy">
              Credentials stay encrypted at rest and run inside isolated read-only MCP sessions.
            </span>
          </div>
        </form>
      </div>
    </div>
  );
}