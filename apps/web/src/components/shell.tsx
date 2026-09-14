"use client";

import { usePathname } from "next/navigation";
import { Sidebar } from "@/components/sidebar";
import { SecurityBanner } from "@/components/security-banner";

export function Shell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const isRoot = pathname === "/";

  if (isRoot) {
    // Root route renders the full-bleed ARIA Tactical HUD (desktop & mobile)
    return <>{children}</>;
  }

  // Subroutes preserve standard sidebar and header layout
  return (
    <div className="flex min-h-screen">
      <Sidebar />
      <div className="flex min-w-0 flex-1 flex-col">
        <SecurityBanner />
        <main className="min-w-0 flex-1 p-4 md:p-8">{children}</main>
      </div>
    </div>
  );
}
