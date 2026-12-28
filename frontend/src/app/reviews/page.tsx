import { Suspense } from "react";
import type { Metadata } from "next";

import {
  ClipLibrary,
} from "@/components/clips/clip-library";

export const metadata: Metadata = {
  title: "Review queue",
};

type Props = {searchParams: Promise<{clip?: string}>};
async function Queue({searchParams}: Props) {
  const {clip} = await searchParams;
  return <ClipLibrary key={clip} initialClip={clip} mode="review" />;
}

export default function ReviewsPage(props: Props) {
  return <Suspense fallback={<p>Loading review queue…</p>}><Queue {...props}/></Suspense>;
}
