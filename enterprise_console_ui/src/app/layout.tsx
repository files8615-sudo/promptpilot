import type { Metadata } from "next";
import { Inter } from "next/font/google";
import "./globals.css";
import Sidebar from "@/components/Sidebar";
import TopNav from "@/components/TopNav";

import { CrisisProvider } from "@/lib/crisisContext";

const inter = Inter({ subsets: ["latin"] });

export const metadata: Metadata = {
  title: "Enterprise AI Runtime Console",
  description: "Unified Command Center for Autonomous AI Workflows",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className={inter.className}>
        <CrisisProvider>
          <div className="app-layout">
          <Sidebar />
          <main className="main-content">
            <TopNav />
            <div className="content-area">
              {children}
            </div>
          </main>
        </div>
        </CrisisProvider>
      </body>
    </html>
  );
}
