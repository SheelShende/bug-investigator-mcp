import { useId } from "react";

export function TrisectMark({ size = 24, className = "" }) {
  const uid = useId().replace(/:/g, "");
  const g = (name) => `${uid}-${name}`;

  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 100 100"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      aria-hidden="true"
    >
      <defs>
        <linearGradient id={g("topL1")} x1="12" y1="12" x2="50" y2="29" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#38e8ff" />
          <stop offset="100%" stopColor="#06b6d4" />
        </linearGradient>
        <linearGradient id={g("topL2")} x1="37" y1="25" x2="50" y2="40" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#0ea5e9" />
          <stop offset="100%" stopColor="#22d3ee" />
        </linearGradient>
        <linearGradient id={g("topL3")} x1="12" y1="21" x2="50" y2="40" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#0284c7" />
          <stop offset="100%" stopColor="#0891b2" />
        </linearGradient>

        <linearGradient id={g("topR1")} x1="88" y1="12" x2="50" y2="29" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#34d399" />
          <stop offset="100%" stopColor="#14b8a6" />
        </linearGradient>
        <linearGradient id={g("topR2")} x1="50" y1="25" x2="63" y2="40" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#0d9488" />
          <stop offset="100%" stopColor="#059669" />
        </linearGradient>
        <linearGradient id={g("topR3")} x1="88" y1="21" x2="50" y2="40" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#10b981" />
          <stop offset="100%" stopColor="#047857" />
        </linearGradient>

        <linearGradient id={g("leftWing")} x1="12" y1="25" x2="33" y2="49" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#38bdf8" />
          <stop offset="100%" stopColor="#3b82f6" />
        </linearGradient>
        <linearGradient id={g("leftBridge")} x1="12" y1="25" x2="48" y2="49" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#2563eb" />
          <stop offset="100%" stopColor="#4f46e5" />
        </linearGradient>
        <linearGradient id={g("leftStemTop")} x1="33" y1="43" x2="48" y2="78" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#3730a3" />
          <stop offset="100%" stopColor="#4f46e5" />
        </linearGradient>
        <linearGradient id={g("leftStemBot")} x1="33" y1="49" x2="48" y2="92" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#818cf8" />
          <stop offset="100%" stopColor="#6366f1" />
        </linearGradient>

        <linearGradient id={g("rightWing")} x1="88" y1="25" x2="67" y2="49" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#34d399" />
          <stop offset="100%" stopColor="#059669" />
        </linearGradient>
        <linearGradient id={g("rightBridge")} x1="88" y1="25" x2="52" y2="49" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#059669" />
          <stop offset="100%" stopColor="#065f46" />
        </linearGradient>
        <linearGradient id={g("rightStemTop")} x1="52" y1="43" x2="67" y2="78" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#34d399" />
          <stop offset="100%" stopColor="#10b981" />
        </linearGradient>
        <linearGradient id={g("rightStemBot")} x1="52" y1="55" x2="67" y2="92" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#059669" />
          <stop offset="100%" stopColor="#047857" />
        </linearGradient>
      </defs>

      {/* Top V-Cap (Cyan -> Teal) */}
      <polygon points="12,21 26,12 50,25 37,29" fill={`url(#${g("topL1")})`} />
      <polygon points="37,29 50,25 50,40" fill={`url(#${g("topL2")})`} />
      <polygon points="12,21 37,29 50,40" fill={`url(#${g("topL3")})`} />
      <polygon points="88,21 74,12 50,25 63,29" fill={`url(#${g("topR1")})`} />
      <polygon points="63,29 50,25 50,40" fill={`url(#${g("topR2")})`} />
      <polygon points="88,21 63,29 50,40" fill={`url(#${g("topR3")})`} />

      {/* Left Blade (Sky Blue -> Indigo/Violet) */}
      <polygon points="12,25.5 33,49 19,42" fill={`url(#${g("leftWing")})`} />
      <polygon points="12,25.5 48,43.5 33,49" fill={`url(#${g("leftBridge")})`} />
      <polygon points="33,49 48,43.5 48,78" fill={`url(#${g("leftStemTop")})`} />
      <polygon points="33,49 48,78 48,92 33,79" fill={`url(#${g("leftStemBot")})`} />

      {/* Right Blade (Mint -> Emerald/Forest Teal) */}
      <polygon points="88,25.5 67,49 81,42" fill={`url(#${g("rightWing")})`} />
      <polygon points="88,25.5 52,43.5 67,49" fill={`url(#${g("rightBridge")})`} />
      <polygon points="67,49 52,43.5 52,78" fill={`url(#${g("rightStemTop")})`} />
      <polygon points="67,49 52,78 52,92 67,79" fill={`url(#${g("rightStemBot")})`} />
    </svg>
  );
}

export default function TrisectLogo({ size = 24, showText = true, className = "" }) {
  return (
    <span className={`trisect-brand ${className}`}>
      <TrisectMark size={size} className="trisect-mark" />
      {showText && <span className="trisect-wordmark">TRISECT</span>}
    </span>
  );
}