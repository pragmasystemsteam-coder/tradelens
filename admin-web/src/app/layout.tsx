import "./globals.css";

import type { Metadata } from "next";
import localFont from "next/font/local";
import type { ReactNode } from "react";

// The customer app's faces, shipped as files (no Google Fonts at build or run time).
const archivo = localFont({
  src: "../fonts/archivo-latin-var.woff2",
  weight: "100 900",
  variable: "--font-archivo",
  display: "swap",
});
const plex = localFont({
  src: "../fonts/ibm-plex-sans-latin-var.woff2",
  weight: "100 700",
  variable: "--font-plex",
  display: "swap",
});

export const metadata: Metadata = {
  title: "TradeLens Admin",
  robots: { index: false, follow: false },
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className={`${archivo.variable} ${plex.variable}`}>
      <body>{children}</body>
    </html>
  );
}
