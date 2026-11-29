// The HTML shell shared by every page (App Router: app/layout.tsx wraps app/page.tsx).
import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./globals.css";

export const metadata: Metadata = {
  title: "Cert Lab Dashboard",
  description: "Read-only view of the certificate inventory",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      {/* suppressHydrationWarning: browser extensions (e.g. ColorZilla adds
          cz-shortcut-listen="true") change <body> before React loads, which
          React reports as a mismatch. This ignores attribute differences on
          <body> ONLY; mismatches anywhere else are still reported. */}
      <body suppressHydrationWarning>{children}</body>
    </html>
  );
}
