import type { Metadata } from "next";

import { ClipLibrary } from "@/components/clips/clip-library";

export const metadata: Metadata = {
  title: "Clip library",
};

export default function ClipsPage() {
  return <ClipLibrary />;
}
