/** Root layout: the shell every page sits in. */
import type { Metadata, Viewport } from "next";
import { Chakra_Petch, Geist } from "next/font/google";
import "./globals.css";
import { NotificationBell } from "@/components/notification-bell";
import { Shell } from "@/components/shell";

const geistSans = Geist({ variable: "--font-geist-sans", subsets: ["latin"] });
const chakra = Chakra_Petch({ variable: "--font-chakra", subsets: ["latin"], weight: ["400", "500", "600"] });

export const metadata: Metadata = {
  title: "ARIA",
  description: "Your personal AI operating system.",
  manifest: "/manifest.webmanifest",
  icons: { icon: "/icon.svg" },
};

export const viewport: Viewport = {
  themeColor: "#050b13",
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" className={`dark ${geistSans.variable} ${chakra.variable}`}>
      <body className="min-h-screen font-sans text-zinc-100 antialiased scheme-dark selection:bg-cyan-400/30">
        <Shell>{children}</Shell>
        <NotificationBell />
      </body>
    </html>
  );
}
