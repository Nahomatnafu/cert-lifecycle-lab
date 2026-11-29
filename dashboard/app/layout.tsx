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
      <body>{children}</body>
    </html>
  );
}
