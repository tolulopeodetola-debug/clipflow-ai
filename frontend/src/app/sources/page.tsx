import type { Metadata } from "next";

import {
  SourceLibrary,
} from "@/components/sources/source-library";

export const metadata: Metadata = {
  title: "Sources",
};

export default function SourcesPage() {
  return <SourceLibrary />;
}
