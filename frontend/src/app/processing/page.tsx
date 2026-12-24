import type { Metadata } from "next";

import {
  ProcessingQueue,
} from "@/components/processing/processing-queue";

export const metadata: Metadata = {
  title: "Processing",
};

export default function ProcessingPage() {
  return <ProcessingQueue />;
}
