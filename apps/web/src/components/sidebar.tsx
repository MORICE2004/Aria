/**
 * Sidebar navigation, in groups.
 *
 * Responsive: full rail with labels on md+ screens; collapses to an
 * icon-only rail on phones so the dashboard works on a small screen.
 */
"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Activity,
  Briefcase,
  Brain,
  CalendarCheck,
  Coins,
  FileText,
  GraduationCap,
  Home,
  MessageSquare,
  MessagesSquare,
  MonitorCog,
  PenLine,
  Phone,
  Radio,
  Search,
  Send,
  ShieldCheck,
  Smartphone,
  TrendingUp,
  type LucideIcon,
} from "lucide-react";

// Every entry must point at a page that exists. "Settings" used to be here and
// linked to a route that was never built, so the one nav item promising control
// over ARIA was the one that 404'd.
const NAV: { group: string; items: { label: string; href: string; icon: LucideIcon }[] }[] = [
  {
    group: "ARIA",
    items: [
      { label: "Home", href: "/", icon: Home },
      { label: "Call ARIA", href: "/call", icon: Phone },
      { label: "Chat", href: "/chat", icon: MessageSquare },
      { label: "Computer", href: "/computer", icon: MonitorCog },
    ],
  },
  {
    group: "Messages",
    items: [
      { label: "Approvals", href: "/approvals", icon: ShieldCheck },
      { label: "Activity", href: "/activity", icon: Activity },
      { label: "WhatsApp", href: "/whatsapp", icon: MessagesSquare },
      { label: "Messages", href: "/messages", icon: Send },
      { label: "Channels", href: "/channels", icon: Radio },
    ],
  },
  {
    group: "Your work",
    items: [
      { label: "Trading", href: "/trading", icon: TrendingUp },
      { label: "Tasks", href: "/tasks", icon: CalendarCheck },
      { label: "Job Tracker", href: "/jobs", icon: Briefcase },
      { label: "Documents", href: "/documents", icon: FileText },
      { label: "Research", href: "/research", icon: Search },
      { label: "Learning", href: "/learning", icon: GraduationCap },
    ],
  },
  {
    group: "Setup",
    items: [
      { label: "Memory", href: "/memory", icon: Brain },
      { label: "Style", href: "/style", icon: PenLine },
      { label: "Costs", href: "/costs", icon: Coins },
      { label: "Phone", href: "/connect", icon: Smartphone },
    ],
  },
];

export function Sidebar() {
  const pathname = usePathname();

  return (
    <aside className="glass sticky top-0 flex h-screen w-14 shrink-0 flex-col overflow-y-auto border-y-0 border-l-0 p-2 md:w-48 md:p-3">
      <Link href="/" className="mb-3 flex items-center gap-3 px-2 py-1">
        <span aria-hidden className="h-4 w-4 shrink-0 rounded-full border-2 border-arc bg-arc/25" />
        <span className="hidden font-display text-lg font-semibold tracking-[0.25em] md:block">ARIA</span>
        <span className="sr-only md:hidden">ARIA</span>
      </Link>

      <nav aria-label="Main navigation">
        {NAV.map(({ group, items }) => (
          <div key={group} className="mb-2 border-t border-cyan-300/10 pt-2">
            <p className="mb-0.5 hidden px-2 text-xs text-zinc-500 md:block">{group}</p>
            {items.map(({ label, href, icon: Icon }) => {
              const active = pathname === href;
              return (
                <Link
                  key={href}
                  href={href}
                  aria-current={active ? "page" : undefined}
                  title={label}
                  className={`flex items-center gap-3 border-l-2 px-2 py-1.5 text-sm transition-colors ${
                    active
                      ? "border-arc bg-cyan-300/10 text-cyan-100"
                      : "border-transparent text-zinc-400 hover:bg-white/5 hover:text-zinc-100"
                  }`}
                >
                  <Icon size={16} aria-hidden />
                  <span className="sr-only md:not-sr-only">{label}</span>
                </Link>
              );
            })}
          </div>
        ))}
      </nav>
    </aside>
  );
}
