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
      className="fixed inset-0 z-50 bg-black/80 flex items-center justify-center p-4"
    >
      <div
        role="dialog"
        aria-label="Why ARIA did this"
        onClick={(e) => e.stopPropagation()}
        className="glass p-5 rounded-lg max-w-lg w-full text-sm text-zinc-100 space-y-3 max-h-[85vh] overflow-y-auto"
      >
        <div className="flex items-center justify-between border-b border-cyan-300/15 pb-2">
          <h2 className="font-medium">Why ARIA did this</h2>
          <button aria-label="Close" onClick={onClose} className="text-zinc-400 hover:text-white">
            ✕
          </button>
        </div>

        {error && <p className="text-amber-300">{error}</p>}

        {explanation && (
          <>
            <div className="grid grid-cols-2 gap-2 text-xs">
              {fields(explanation).map(([label, value]) => (
                <div key={label}>
                  <span className="text-zinc-400">{label}:</span>{" "}
                  <span className={value === null ? "text-zinc-400 italic" : "text-white"}>
                    {value ?? "not recorded"}
                  </span>
                </div>
              ))}
            </div>

            {explanation.reply && (
              <div className="p-2 rounded bg-void text-xs">
                <div className="text-zinc-400 text-xs">Reply</div>
                <div className="text-white">{explanation.reply}</div>
              </div>
            )}

            {explanation.decision_reasons.length > 0 && (
              <ul className="list-disc pl-4 text-xs text-zinc-300">
                {explanation.decision_reasons.map((reason) => (
                  <li key={reason}>{reason}</li>
                ))}
              </ul>
            )}

            <div className="p-2.5 rounded bg-void border border-cyan-300/15 space-y-1">
              <div className="text-xs text-zinc-400">Delivery</div>
              <div className="text-cyan-300">
                {explanation.delivery.status ?? "no delivery recorded"}
                {explanation.delivery.status &&
                  !explanation.delivery.confirmed_by_transport &&
                  " (not confirmed by the WhatsApp sender)"}
              </div>
              {explanation.delivery.detail && (
                <div className="text-zinc-400">{explanation.delivery.detail}</div>
              )}
            </div>

            <div className="space-y-1">
              <div className="text-xs text-zinc-400">Audit trail</div>
              {explanation.audit_trail.length === 0 ? (
                <div className="text-zinc-400 italic">No audit events recorded.</div>
              ) : (
                explanation.audit_trail.map((entry) => (
                  <div key={`${entry.time}-${entry.event}`} className="text-xs">
                    <span className="text-zinc-400">{entry.time.slice(11, 19)}</span>{" "}
                    <span className="text-cyan-100">{entry.event}</span> {entry.detail}
                  </div>
                ))
              )}
              <div className="text-xs text-zinc-400">{explanation.timeline_note}</div>
            </div>
          </>
        )}

        <div className="flex justify-end pt-2">
          <button
            onClick={onClose}
            className="rounded-lg border border-cyan-300/20 px-3 py-1.5 text-sm hover:bg-cyan-300/10"
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
