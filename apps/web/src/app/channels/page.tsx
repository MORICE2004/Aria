/**
 * Multi-Channel Control Center — WhatsApp, Telegram, Instagram, and Email.
 *
 * ARIA unifies all communication channels into a single brain, memory graph,
 * and safety gateway. This hub allows Morice to inspect channel status,
 * configure webhooks, and see live cross-channel inbound activity.
 */
"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  CheckCircle2,
  AlertCircle,
  Radio,
  Send,
  Mail,
  Copy,
  Check,
  RefreshCw,
  ExternalLink,
  ShieldCheck,
  Bot,
  MessageSquare,
  ArrowRight,
} from "lucide-react";
import { api, API_URL, type WaOverview } from "@/lib/api";

type TelegramStatus = {
  configured: boolean;
  webhook_secret_configured: boolean;
};

type InstagramStatus = {
  configured: boolean;
  account_id: string | null;
  verify_token_configured: boolean;
};

export default function ChannelsPage() {
  const [waData, setWaData] = useState<WaOverview | null>(null);
  const [tgStatus, setTgStatus] = useState<TelegramStatus | null>(null);
  const [igStatus, setIgStatus] = useState<InstagramStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  // Telegram webhook setter state
  const [tgWebhookUrl, setTgWebhookUrl] = useState(
    typeof window !== "undefined"
      ? `${window.location.origin.includes("localhost") || window.location.origin.includes("127.0.0.1") ? "https://jonathan-cio-dispatch-unless.trycloudflare.com" : window.location.origin}/telegram/webhook`
      : "https://jonathan-cio-dispatch-unless.trycloudflare.com/telegram/webhook",
  );
  const [tgWebhookMsg, setTgWebhookMsg] = useState<string | null>(null);
  const [tgBusy, setTgBusy] = useState(false);

  const fetchAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [wa, tg, ig] = await Promise.allSettled([
        api.waOverview(),
        api.getTelegramStatus(),
        api.getInstagramStatus(),
      ]);

      if (wa.status === "fulfilled") setWaData(wa.value);
      if (tg.status === "fulfilled") setTgStatus(tg.value);
      if (ig.status === "fulfilled") setIgStatus(ig.value);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const first = setTimeout(fetchAll, 0);
    return () => clearTimeout(first);
  }, [fetchAll]);

  const copyToClipboard = async (text: string, key: string) => {
    await navigator.clipboard.writeText(text);
    setCopiedKey(key);
    setTimeout(() => setCopiedKey(null), 2000);
  };

  const handleSetTelegramWebhook = async () => {
    if (!tgWebhookUrl.trim()) return;
    setTgBusy(true);
    setTgWebhookMsg(null);
    try {
      const res = await api.setTelegramWebhook(tgWebhookUrl.trim());
      if (res.ok) {
        setTgWebhookMsg("✓ Webhook registered successfully with Telegram Bot API!");
      } else {
        setTgWebhookMsg(`Telegram response: ${res.description || "Updated"}`);
      }
    } catch (err) {
      setTgWebhookMsg(`Error: ${(err as Error).message}`);
    } finally {
      setTgBusy(false);
    }
  };

  const publicBase = "https://jonathan-cio-dispatch-unless.trycloudflare.com";
  const igWebhookUrl = `${publicBase}/instagram/webhook`;
  const igVerifyToken = "aria_instagram_secret";

  return (
    <div className="mx-auto max-w-5xl space-y-8 pb-12">
      {/* Page Header */}
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-zinc-800/80 pb-5">
        <div>
          <div className="flex items-center gap-2 text-cyan-400">
            <Radio size={18} className="animate-pulse" />
            <span className="text-xs font-semibold uppercase tracking-wider">Multi-Channel Hub</span>
          </div>
          <h1 className="mt-1 text-2xl font-bold tracking-tight text-white md:text-3xl">
            Unified Communication Channels
          </h1>
          <p className="mt-1 text-sm text-zinc-400">
            Connect ARIA to WhatsApp, Telegram, Instagram DMs/Reels, and Email with shared intelligence & tone.
          </p>
        </div>

        <button
          onClick={fetchAll}
          disabled={loading}
          className="flex items-center gap-2 rounded-lg border border-zinc-700 bg-zinc-800/60 px-3.5 py-2 text-xs font-medium text-zinc-300 hover:bg-zinc-800 hover:text-white transition"
        >
          <RefreshCw size={14} className={loading ? "animate-spin" : ""} />
          Refresh Status
        </button>
      </div>

      {error && (
        <div className="flex items-center gap-3 rounded-lg border border-red-500/30 bg-red-950/20 p-4 text-sm text-red-300">
          <AlertCircle size={18} className="shrink-0 text-red-400" />
          <span>{error}</span>
        </div>
      )}

      {/* Grid of 4 Channels */}
      <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
        {/* WhatsApp Card */}
        <div className="glass flex flex-col justify-between rounded-xl p-6 border border-zinc-800 hover:border-zinc-700/80 transition">
          <div>
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">
                  <MessageSquare size={20} />
                </div>
                <div>
                  <h3 className="text-base font-semibold text-white">WhatsApp</h3>
                  <p className="text-xs text-zinc-400">Direct Baileys socket bridge</p>
                </div>
              </div>
              <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/10 px-2.5 py-0.5 text-xs font-medium text-emerald-400 border border-emerald-500/20">
                <CheckCircle2 size={12} /> Connected
              </span>
            </div>

            <p className="mt-4 text-xs text-zinc-400 leading-relaxed">
              Monitors chats, transcribes incoming voice notes, extracts tone/phrasing patterns, and executes approved replies.
            </p>

            <div className="mt-4 rounded-lg bg-zinc-900/80 p-3 text-xs border border-zinc-800/60 space-y-1.5">
              <div className="flex justify-between text-zinc-400">
                <span>Autonomy Mode:</span>
                <span className="font-mono text-cyan-300 uppercase">{waData?.mode ?? "observe"}</span>
              </div>
              <div className="flex justify-between text-zinc-400">
                <span>Total Contacts:</span>
                <span className="font-mono text-zinc-200">{waData?.contacts?.length ?? 0}</span>
              </div>
              <div className="flex justify-between text-zinc-400">
                <span>Emergency Stop:</span>
                <span className={`font-mono ${waData?.emergency_stop ? "text-red-400" : "text-emerald-400"}`}>
                  {waData?.emergency_stop ? "ENGAGED" : "Clear"}
                </span>
              </div>
            </div>
          </div>

          <div className="mt-6 pt-4 border-t border-zinc-800/60">
            <Link
              href="/whatsapp"
              className="inline-flex items-center gap-2 text-xs font-medium text-cyan-400 hover:text-cyan-300 transition"
            >
              Open WhatsApp Trust & Policy Manager <ArrowRight size={13} />
            </Link>
          </div>
        </div>

        {/* Telegram Card */}
        <div className="glass flex flex-col justify-between rounded-xl p-6 border border-zinc-800 hover:border-zinc-700/80 transition">
          <div>
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-sky-500/10 text-sky-400 border border-sky-500/20">
                  <Send size={20} />
                </div>
                <div>
                  <h3 className="text-base font-semibold text-white">Telegram</h3>
                  <p className="text-xs text-zinc-400">Official Telegram Bot API</p>
                </div>
              </div>
              {tgStatus?.configured ? (
                <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/10 px-2.5 py-0.5 text-xs font-medium text-emerald-400 border border-emerald-500/20">
                  <CheckCircle2 size={12} /> Active
                </span>
              ) : (
                <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-500/10 px-2.5 py-0.5 text-xs font-medium text-amber-400 border border-amber-500/20">
                  <AlertCircle size={12} /> Token Needed
                </span>
              )}
            </div>

            <p className="mt-4 text-xs text-zinc-400 leading-relaxed">
              Handles DMs, voice notes, photos, and documents via Telegram Bot API with Markdown rendering and fallback.
            </p>

            <div className="mt-4 space-y-2">
              <div className="rounded-lg bg-zinc-900/80 p-3 text-xs border border-zinc-800/60">
                <label className="block text-[11px] font-medium text-zinc-400 mb-1">
                  Telegram Webhook URL
                </label>
                <div className="flex gap-2">
                  <input
                    type="text"
                    value={tgWebhookUrl}
                    onChange={(e) => setTgWebhookUrl(e.target.value)}
                    className="flex-1 rounded bg-zinc-950 px-2.5 py-1.5 font-mono text-[11px] text-zinc-200 border border-zinc-800 focus:border-cyan-500 focus:outline-none"
                  />
                  <button
                    onClick={handleSetTelegramWebhook}
                    disabled={tgBusy}
                    className="shrink-0 rounded bg-cyan-600 px-3 py-1.5 text-[11px] font-medium text-white hover:bg-cyan-500 transition disabled:opacity-50"
                  >
                    {tgBusy ? "Setting..." : "Register"}
                  </button>
                </div>
                {tgWebhookMsg && (
                  <p className="mt-2 text-[11px] text-cyan-300">{tgWebhookMsg}</p>
                )}
              </div>
            </div>
          </div>

          <div className="mt-6 pt-4 border-t border-zinc-800/60">
            <span className="text-[11px] text-zinc-500">
              Bot token in <code className="text-zinc-400 font-mono">apps/api/.env</code> as <code className="text-zinc-400 font-mono">TELEGRAM_BOT_TOKEN</code>
            </span>
          </div>
        </div>

        {/* Instagram Card */}
        <div className="glass flex flex-col justify-between rounded-xl p-6 border border-zinc-800 hover:border-zinc-700/80 transition">
          <div>
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-pink-500/10 text-pink-400 border border-pink-500/20">
                  <Bot size={20} />
                </div>
                <div>
                  <h3 className="text-base font-semibold text-white">Instagram</h3>
                  <p className="text-xs text-zinc-400">Meta Graph API (DMs & Reel Comments)</p>
                </div>
              </div>
              {igStatus?.configured ? (
                <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/10 px-2.5 py-0.5 text-xs font-medium text-emerald-400 border border-emerald-500/20">
                  <CheckCircle2 size={12} /> Configured
                </span>
              ) : (
                <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-500/10 px-2.5 py-0.5 text-xs font-medium text-amber-400 border border-amber-500/20">
                  <AlertCircle size={12} /> Ready for Webhook
                </span>
              )}
            </div>

            <p className="mt-4 text-xs text-zinc-400 leading-relaxed">
              Receives Instagram Direct Messages and Reel/Post comments via Meta webhooks, drafts contextual responses in Morice&apos;s tone, and executes replies.
            </p>

            <div className="mt-4 space-y-2 rounded-lg bg-zinc-900/80 p-3 text-xs border border-zinc-800/60">
              <div>
                <span className="text-[11px] text-zinc-400 block mb-1">Callback URL (Meta App Dashboard):</span>
                <div className="flex items-center justify-between rounded bg-zinc-950 px-2 py-1.5 font-mono text-[11px] text-zinc-300 border border-zinc-800">
                  <span className="truncate">{igWebhookUrl}</span>
                  <button
                    onClick={() => copyToClipboard(igWebhookUrl, "ig_url")}
                    className="ml-2 text-zinc-400 hover:text-white"
                  >
                    {copiedKey === "ig_url" ? <Check size={13} className="text-emerald-400" /> : <Copy size={13} />}
                  </button>
                </div>
              </div>

              <div>
                <span className="text-[11px] text-zinc-400 block mb-1">Verify Token:</span>
                <div className="flex items-center justify-between rounded bg-zinc-950 px-2 py-1.5 font-mono text-[11px] text-zinc-300 border border-zinc-800">
                  <span>{igVerifyToken}</span>
                  <button
                    onClick={() => copyToClipboard(igVerifyToken, "ig_tok")}
                    className="ml-2 text-zinc-400 hover:text-white"
                  >
                    {copiedKey === "ig_tok" ? <Check size={13} className="text-emerald-400" /> : <Copy size={13} />}
                  </button>
                </div>
              </div>
            </div>
          </div>

          <div className="mt-6 pt-4 border-t border-zinc-800/60">
            <span className="text-[11px] text-zinc-500">
              Subscribe to <code className="text-zinc-400 font-mono">messages</code> and <code className="text-zinc-400 font-mono">comments</code> fields in Meta App
            </span>
          </div>
        </div>

        {/* Email Card */}
        <div className="glass flex flex-col justify-between rounded-xl p-6 border border-zinc-800 hover:border-zinc-700/80 transition">
          <div>
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-indigo-500/10 text-indigo-400 border border-indigo-500/20">
                  <Mail size={20} />
                </div>
                <div>
                  <h3 className="text-base font-semibold text-white">Email (IMAP / SMTP)</h3>
                  <p className="text-xs text-zinc-400">Background Sync & Action Gateway</p>
                </div>
              </div>
              <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/10 px-2.5 py-0.5 text-xs font-medium text-emerald-400 border border-emerald-500/20">
                <CheckCircle2 size={12} /> Worker Active
              </span>
            </div>

            <p className="mt-4 text-xs text-zinc-400 leading-relaxed">
              Automatically syncs unread emails in the background every 60s, prepares draft replies, and dispatches approved emails via SMTP.
            </p>

            <div className="mt-4 rounded-lg bg-zinc-900/80 p-3 text-xs border border-zinc-800/60 space-y-1.5">
              <div className="flex justify-between text-zinc-400">
                <span>Security Gateway:</span>
                <span className="font-mono text-emerald-400 flex items-center gap-1">
                  <ShieldCheck size={13} /> Strict Approval
                </span>
              </div>
              <div className="flex justify-between text-zinc-400">
                <span>Ingest Interval:</span>
                <span className="font-mono text-zinc-200">60 seconds</span>
              </div>
              <div className="flex justify-between text-zinc-400">
                <span>Supported:</span>
                <span className="font-mono text-zinc-300">Gmail, Outlook, Custom IMAP</span>
              </div>
            </div>
          </div>

          <div className="mt-6 pt-4 border-t border-zinc-800/60">
            <Link
              href="/messages"
              className="inline-flex items-center gap-2 text-xs font-medium text-cyan-400 hover:text-cyan-300 transition"
            >
              Draft or Send Email via Gateway <ArrowRight size={13} />
            </Link>
          </div>
        </div>
      </div>

      {/* Intelligence & Shared Brain Feature Banner */}
      <div className="glass rounded-xl p-6 border border-cyan-500/20 bg-gradient-to-r from-cyan-950/20 via-zinc-900/60 to-purple-950/20">
        <div className="flex items-start gap-4">
          <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-cyan-500/10 text-cyan-400 border border-cyan-500/30">
            <ShieldCheck size={22} />
          </div>
          <div>
            <h3 className="text-base font-semibold text-white">
              Shared Intelligence & Anti-Hallucination Pipeline
            </h3>
            <p className="mt-1 text-xs text-zinc-300 leading-relaxed">
              Every message arriving via Telegram, Instagram, WhatsApp, or Email runs through the same core intelligence engine:
            </p>
            <ul className="mt-3 grid grid-cols-1 md:grid-cols-2 gap-2 text-xs text-zinc-400">
              <li className="flex items-center gap-2">
                <span className="h-1.5 w-1.5 rounded-full bg-cyan-400" />
                <strong>Semantic Memory Grounding:</strong> Pulls relevant facts from Morice&apos;s knowledge graph.
              </li>
              <li className="flex items-center gap-2">
                <span className="h-1.5 w-1.5 rounded-full bg-cyan-400" />
                <strong>Tone & Sheng Adaptation:</strong> Code-switches naturally depending on platform & contact familiarity.
              </li>
              <li className="flex items-center gap-2">
                <span className="h-1.5 w-1.5 rounded-full bg-cyan-400" />
                <strong>Action Gateway Verification:</strong> Sensitive actions and risky promises are never executed without approval.
              </li>
              <li className="flex items-center gap-2">
                <span className="h-1.5 w-1.5 rounded-full bg-cyan-400" />
                <strong>Zero Duplicate Processing:</strong> Cryptographic deduplication prevents double-replies across all channels.
              </li>
            </ul>
          </div>
        </div>
      </div>
    </div>
  );
}
