/** Why ARIA did something: the stored records, with "not recorded" where there are none. */
"use client";

import type { JarvisExplanation } from "@/lib/api";

/** Each value is null when nothing was recorded for it. */
const fields = (e: JarvisExplanation): [string, string | null][] => [
  ["Contact", e.contact_name],
  ["Relationship", e.relationship],
  ["Decision", e.decision],
  ["Risk", e.risk_level],
  ["Autonomy mode", e.autonomy_mode],
  [
    "Voice confidence",
    e.communication_confidence === null ? null : `${Math.round(e.communication_confidence * 100)}%`,
  ],
];

export function Explanation({
  explanation,
  error,
  onClose,
}: {
  explanation: JarvisExplanation | null;
  error: string | null;
  onClose: () => void;
}) {
  return (
    <div
      onClick={onClose}
      className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4"
    >
      <div
        role="dialog"
        aria-label="Why ARIA did this"
        onClick={(e) => e.stopPropagation()}
        className="hud-bracket bg-surface-container-low border border-primary-container/60 p-5 rounded-lg max-w-lg w-full font-mono text-xs text-on-surface shadow-[0_0_30px_rgba(0,242,254,0.25)] space-y-3 max-h-[85vh] overflow-y-auto"
      >
        <div className="flex items-center justify-between border-b border-outline-variant/30 pb-2">
          <div className="flex items-center gap-2 text-primary font-bold text-sm">
            <span className="material-symbols-outlined text-primary-container text-base">psychology</span>
            <span>WHY ARIA DID THIS</span>
          </div>
          <button aria-label="Close" onClick={onClose} className="text-outline hover:text-white">
            ✕
          </button>
        </div>

        {error && <p className="text-tertiary-fixed-dim">{error}</p>}

        {explanation && (
          <>
            <div className="grid grid-cols-2 gap-2 text-[11px]">
              {fields(explanation).map(([label, value]) => (
                <div key={label}>
                  <span className="text-outline-variant uppercase">{label}:</span>{" "}
                  <span className={value === null ? "text-outline italic" : "text-white"}>
                    {value ?? "not recorded"}
                  </span>
                </div>
              ))}
            </div>

            {explanation.reply && (
              <div className="p-2 rounded bg-surface-container text-[11px]">
                <div className="text-outline-variant uppercase text-[10px]">Reply</div>
                <div className="text-white">{explanation.reply}</div>
              </div>
            )}

            {explanation.decision_reasons.length > 0 && (
              <ul className="list-disc pl-4 text-[11px] text-on-surface-variant">
                {explanation.decision_reasons.map((reason) => (
                  <li key={reason}>{reason}</li>
                ))}
              </ul>
            )}

            <div className="p-2.5 rounded bg-surface-container-lowest border border-outline-variant/40 space-y-1">
              <div className="text-[10px] text-outline-variant uppercase">Delivery</div>
              <div className="text-primary-container">
                {explanation.delivery.status ?? "no delivery recorded"}
                {explanation.delivery.status &&
                  !explanation.delivery.confirmed_by_transport &&
                  " (not confirmed by the WhatsApp sender)"}
              </div>
              {explanation.delivery.detail && (
                <div className="text-outline">{explanation.delivery.detail}</div>
              )}
            </div>

            <div className="space-y-1">
              <div className="text-[10px] text-outline-variant uppercase">Audit trail</div>
              {explanation.audit_trail.length === 0 ? (
                <div className="text-outline italic">No audit events recorded.</div>
              ) : (
                explanation.audit_trail.map((entry) => (
                  <div key={`${entry.time}-${entry.event}`} className="text-[11px]">
                    <span className="text-outline-variant">{entry.time.slice(11, 19)}</span>{" "}
                    <span className="text-primary">{entry.event}</span> {entry.detail}
                  </div>
                ))
              )}
              <div className="text-[10px] text-outline">{explanation.timeline_note}</div>
            </div>
          </>
        )}

        <div className="flex justify-end pt-2">
          <button
            onClick={onClose}
            className="px-3 py-1 bg-primary-container text-black font-bold rounded text-xs"
          >
            CLOSE
          </button>
        </div>
      </div>
    </div>
  );
}
