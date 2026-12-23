import type { Metadata, Viewport } from "next";
import { Barlow, Barlow_Condensed } from "next/font/google";
import { Footer, Header } from "@/components/shell";
import "./globals.css";

const body = Barlow({ variable: "--font-body", subsets: ["latin", "latin-ext"], weight: ["400", "500", "600"] });
const condensed = Barlow_Condensed({ variable: "--font-condensed", subsets: ["latin", "latin-ext"], weight: ["500", "600", "700"] });

export const metadata: Metadata = {
  title: { default: "CS2 Forecast", template: "%s | CS2 Forecast" },
  description: "Calibrated win probabilities for upcoming professional Counter-Strike 2 matches, with every prediction kept on record.",
};

export const viewport: Viewport = { themeColor: "#0b0d0c" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${body.variable} ${condensed.variable}`}>
      <body className="flex min-h-screen flex-col antialiased">
        <Header />
        <main className="mx-auto w-full max-w-6xl flex-1 px-4 pb-16 pt-6 sm:px-6">{children}</main>
        <Footer />
      </body>
    </html>
  );
}
