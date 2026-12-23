import { useEffect, useState } from "react";
import {
  X,
  Plus,
  GitBranch,
  Terminal,
  Database,
  ShieldCheck,
  Loader2,
  AlertCircle,
} from "lucide-react";
import { createProject, fetchEnvKeyNames } from "../lib/api";

const INITIAL_FORM = {
  name: "",
  description: "",
  githubRepo: "",
  githubTokenMode: "existing", // "existing" | "new"
  githubTokenEnv: "GITHUB_TOKEN",
  githubTokenValue: "",
  logProvider: "render", // "file" | "render"
  logTarget: "",
  logKeyMode: "existing",
  logApiKeyEnv: "RENDER_API_KEY",
  logApiKeyValue: "",
  dbType: "postgres", // "sqlite" | "postgres" | "mysql"
  dbTarget: "data/sample.db",
  dbUrlMode: "new",
  dbUrlEnv: "",
  dbUrlValue: "",
  setAsDefault: false,
};

export default function ConnectProjectModal({ open, onClose, onCreated }) {
  const [form, setForm] = useState(INITIAL_FORM);
  const [envKeys, setEnvKeys] = useState([]);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    setError("");
    setForm(INITIAL_FORM);

    fetchEnvKeyNames()
      .then((data) => {
        const keys = data.keys || [];
        setEnvKeys(keys);
        setForm((prev) => ({
          ...prev,
          githubTokenEnv: keys.includes("GITHUB_TOKEN") ? "GITHUB_TOKEN" : keys[0] || "",
          githubTokenMode: keys.length ? "existing" : "new",
          logApiKeyEnv: keys.includes("RENDER_API_KEY") ? "RENDER_API_KEY" : keys[0] || "",
          logKeyMode: keys.includes("RENDER_API_KEY") ? "existing" : "new",
          dbUrlEnv: keys.find((k) => k.includes("DATABASE_URL") || k.includes("DB_URL")) || keys[0] || "",
        }));
      })
      .catch(() => {
        setEnvKeys([]);
      });
  }, [open]);

  if (!open) return null;

  const update = (field, value) => {
    setForm((prev) => ({ ...prev, [field]: value }));
  };

  const handleNameChange = (raw) => {
    const slug = raw.toLowerCase().replace(/[^a-z0-9_-]/g, "-");
    update("name", slug);
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError("");
    setSubmitting(true);

    const payload = {
      name: form.name.trim(),
      description: form.description.trim(),
      github_repo: form.githubRepo.trim(),
      github_token_env: form.githubTokenMode === "existing" ? form.githubTokenEnv : null,
      github_token_value: form.githubTokenMode === "new" ? form.githubTokenValue.trim() : null,
      log_provider: form.logProvider,
      log_target: form.logTarget.trim(),
      log_api_key_env:
        form.logProvider === "render" && form.logKeyMode === "existing" ? form.logApiKeyEnv : null,
      log_api_key_value:
        form.logProvider === "render" && form.logKeyMode === "new"
          ? form.logApiKeyValue.trim()
          : null,
      db_type: form.dbType,
      db_target: form.dbType === "sqlite" ? form.dbTarget.trim() : null,
      db_url_env:
        form.dbType !== "sqlite" && form.dbUrlMode === "existing" ? form.dbUrlEnv : null,
      db_url_value:
        form.dbType !== "sqlite" && form.dbUrlMode === "new" ? form.dbUrlValue.trim() : null,
      set_as_default: form.setAsDefault,
    };

    try {
      const res = await createProject(payload);
      onCreated(res.project);
      onClose();
    } catch (err) {
      setError(err.message || "Failed to connect project.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose} role="dialog" aria-modal="true">
      <div className="modal-card connect-modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <div className="modal-title">
            <Plus size={15} />
            <strong>Connect Project</strong>
            <span className="modal-sub">Registers in projects.json · writes secrets to .env</span>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close">
            <X size={15} />
          </button>
        </div>

        <form className="connect-form" onSubmit={handleSubmit}>
          {error && (
            <div className="form-error">
              <AlertCircle size={14} />
              <span>{error}</span>
            </div>
          )}

          {/* Project Identity */}
          <div className="form-grid-2">
            <label className="field">
              <span>Project ID *</span>
              <input
                type="text"
                required
                value={form.name}
                onChange={(e) => handleNameChange(e.target.value)}
                placeholder="e.g. billing-api"
              />
            </label>
            <label className="field">
              <span>Description</span>
              <input
                type="text"
                value={form.description}
                onChange={(e) => update("description", e.target.value)}
                placeholder="e.g. FastAPI + Supabase production backend"
              />
            </label>
          </div>

          {/* 1. GitHub MCP */}
          <div className="form-section">
            <div className="form-section-head srv-github">
              <GitBranch size={13} />
              <span>GitHub MCP Server</span>
            </div>
            <div className="form-grid-2">
              <label className="field">
                <span>Repository (owner/repo) *</span>
                <input
                  type="text"
                  required
                  value={form.githubRepo}
                  onChange={(e) => update("githubRepo", e.target.value)}
                  placeholder="SheelShende/my-backend"
                />
              </label>

              <div className="field">
                <div className="field-label-row">
                  <span>Read-Only PAT</span>
                  <div className="seg-mini">
                    <button
                      type="button"
                      className={form.githubTokenMode === "existing" ? "active" : ""}
                      onClick={() => update("githubTokenMode", "existing")}
                      disabled={envKeys.length === 0}
                    >
                      Existing .env
                    </button>
                    <button
                      type="button"
                      className={form.githubTokenMode === "new" ? "active" : ""}
                      onClick={() => update("githubTokenMode", "new")}
                    >
                      New token
                    </button>
                  </div>
                </div>
                {form.githubTokenMode === "existing" ? (
                  <select
                    value={form.githubTokenEnv}
                    onChange={(e) => update("githubTokenEnv", e.target.value)}
                  >
                    {envKeys.map((k) => (
                      <option key={k} value={k}>
                        {k}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    type="password"
                    required
                    value={form.githubTokenValue}
                    onChange={(e) => update("githubTokenValue", e.target.value)}
                    placeholder="github_pat_..."
                  />
                )}
              </div>
            </div>
          </div>

          {/* 2. Logs MCP */}
          <div className="form-section">
            <div className="form-section-head srv-logs">
              <Terminal size={13} />
              <span>Logs MCP Server</span>
              <div className="seg-group">
                <button
                  type="button"
                  className={form.logProvider === "render" ? "active" : ""}
                  onClick={() => {
                    update("logProvider", "render");
                    if (form.logTarget === "data/prod.log") update("logTarget", "");
                  }}
                >
                  Render API
                </button>
                <button
                  type="button"
                  className={form.logProvider === "file" ? "active" : ""}
                  onClick={() => {
                    update("logProvider", "file");
                    if (!form.logTarget || form.logTarget.startsWith("srv-")) {
                      update("logTarget", "data/prod.log");
                    }
                  }}
                >
                  Local File
                </button>
              </div>
            </div>

            {form.logProvider === "file" ? (
              <label className="field">
                <span>Log File Path *</span>
                <input
                  type="text"
                  required
                  value={form.logTarget}
                  onChange={(e) => update("logTarget", e.target.value)}
                  placeholder="data/prod.log"
                />
              </label>
            ) : (
              <div className="form-grid-2">
                <label className="field">
                  <span>Render Service ID *</span>
                  <input
                    type="text"
                    required
                    value={form.logTarget}
                    onChange={(e) => update("logTarget", e.target.value)}
                    placeholder="srv-xxxxxxxxxxxx"
                  />
                </label>

                <div className="field">
                  <div className="field-label-row">
                    <span>Render API Key</span>
                    <div className="seg-mini">
                      <button
                        type="button"
                        className={form.logKeyMode === "existing" ? "active" : ""}
                        onClick={() => update("logKeyMode", "existing")}
                        disabled={envKeys.length === 0}
                      >
                        Existing .env
                      </button>
                      <button
                        type="button"
                        className={form.logKeyMode === "new" ? "active" : ""}
                        onClick={() => update("logKeyMode", "new")}
                      >
                        New key
                      </button>
                    </div>
                  </div>
                  {form.logKeyMode === "existing" ? (
                    <select
                      value={form.logApiKeyEnv}
                      onChange={(e) => update("logApiKeyEnv", e.target.value)}
                    >
                      {envKeys.map((k) => (
                        <option key={k} value={k}>
                          {k}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <input
                      type="password"
                      required
                      value={form.logApiKeyValue}
                      onChange={(e) => update("logApiKeyValue", e.target.value)}
                      placeholder="rnd_..."
                    />
                  )}
                </div>
              </div>
            )}
          </div>

          {/* 3. Database MCP */}
          <div className="form-section">
            <div className="form-section-head srv-db">
              <Database size={13} />
              <span>Database MCP Server</span>
              <div className="seg-group">
                {["postgres", "sqlite", "mysql"].map((t) => (
                  <button
                    key={t}
                    type="button"
                    className={form.dbType === t ? "active" : ""}
                    onClick={() => update("dbType", t)}
                  >
                    {t === "postgres" ? "PostgreSQL" : t === "mysql" ? "MySQL" : "SQLite"}
                  </button>
                ))}
              </div>
            </div>

            {form.dbType === "sqlite" ? (
              <label className="field">
                <span>SQLite File Path *</span>
                <input
                  type="text"
                  required
                  value={form.dbTarget}
                  onChange={(e) => update("dbTarget", e.target.value)}
                  placeholder="data/sample.db"
                />
              </label>
            ) : (
              <div className="field">
                <div className="field-label-row">
                  <span>Read-Only Connection URI *</span>
                  <div className="seg-mini">
                    <button
                      type="button"
                      className={form.dbUrlMode === "new" ? "active" : ""}
                      onClick={() => update("dbUrlMode", "new")}
                    >
                      Paste URI
                    </button>
                    <button
                      type="button"
                      className={form.dbUrlMode === "existing" ? "active" : ""}
                      onClick={() => update("dbUrlMode", "existing")}
                      disabled={envKeys.length === 0}
                    >
                      Existing .env
                    </button>
                  </div>
                </div>
                {form.dbUrlMode === "existing" ? (
                  <select
                    value={form.dbUrlEnv}
                    onChange={(e) => update("dbUrlEnv", e.target.value)}
                  >
                    {envKeys.map((k) => (
                      <option key={k} value={k}>
                        {k}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    type="password"
                    required
                    value={form.dbUrlValue}
                    onChange={(e) => update("dbUrlValue", e.target.value)}
                    placeholder={
                      form.dbType === "postgres"
                        ? "postgresql://user:pass@host:5432/db?sslmode=require"
                        : "mysql://user:pass@127.0.0.1:3306/db"
                    }
                  />
                )}
                {form.dbType === "postgres" && form.dbUrlMode === "new" && (
                  <span className="field-hint">
                    For Supabase, use the Session Pooler URI on port 5432 with ?sslmode=require.
                  </span>
                )}
              </div>
            )}
          </div>

          <div className="connect-footer">
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={form.setAsDefault}
                onChange={(e) => update("setAsDefault", e.target.checked)}
              />
              <span>Set as default project</span>
            </label>

            <div className="connect-footer-right">
              <span className="sec-note">
                <ShieldCheck size={12} /> Read-only enforced
              </span>
              <button type="button" className="ghost-btn" onClick={onClose} disabled={submitting}>
                Cancel
              </button>
              <button type="submit" className="primary-sm-btn" disabled={submitting}>
                {submitting ? <Loader2 size={13} className="spin" /> : <Plus size={13} />}
                {submitting ? "Connecting..." : "Connect & Boot"}
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
}