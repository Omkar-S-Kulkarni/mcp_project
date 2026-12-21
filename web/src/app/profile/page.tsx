import type { Metadata } from "next";
import { ProfileManager } from "@/components/ProfileManager";

export const metadata: Metadata = {
  title: "Twiggy Genie — Profile & MCP Tokens",
  description: "Edit food safety preferences, location, and manage personal MCP bearer tokens.",
};

export default function ProfilePage() {
  return <ProfileManager />;
}
