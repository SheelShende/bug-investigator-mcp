import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { X, Download, Copy, Check, FileText } from "lucide-react";

export default function ReportModal({ filename, content, onClose, onDownload }) {
  const [copied, setCopied] = useState(false);

  if (!filename) return null;

  const handleCopy = async () => {
    await navigator.clipboard.writeText(content || "");
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  return (
    <div className="modal-backdrop" onClick={onClose} role="dialog" aria-modal="true">
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <div className="modal-title">
            <FileText size={15} />
            <code>{filename}</code>
          </div>
          <div className="modal-actions">
            <button type="button" className="ghost-btn" onClick={handleCopy}>
              {copied ? <Check size={13} /> : <Copy size={13} />}
              {copied ? "Copied" : "Copy MD"}
            </button>
            <button type="button" className="primary-sm-btn" onClick={() => onDownload(filename)}>
              <Download size={13} /> Download .md
            </button>
            <button type="button" className="icon-btn" onClick={onClose} aria-label="Close">
              <X size={15} />
            </button>
          </div>
        </div>
        <div className="modal-body markdown-prose">
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{content || "Loading report..."}</ReactMarkdown>
        </div>
      </div>
    </div>
  );
}