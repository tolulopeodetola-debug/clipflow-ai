import type { Metadata } from "next";

import {
  ClipLibrary,
} from "@/components/clips/clip-library";

export const metadata: Metadata = {
  title: "Review queue",
};

export default function ReviewsPage() {
  return <ClipLibrary mode="review" />;
}
