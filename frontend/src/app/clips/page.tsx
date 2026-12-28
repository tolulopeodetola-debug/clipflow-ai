import { Suspense } from "react";
import type { Metadata } from "next";

import {
  ClipLibrary,
} from "@/components/clips/clip-library";

export const metadata: Metadata = {
  title: "Clip library",
};

type Props = {searchParams: Promise<{clip?: string}>};
async function Queue({searchParams}: Props) {
  const {clip} = await searchParams;
  return <ClipLibrary key={clip} initialClip={clip} mode="library" />;
}

export default function ClipsPage(props: Props) {
  return <Suspense fallback={<p>Loading clip library…</p>}><Queue {...props}/></Suspense>;
}
