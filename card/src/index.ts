import { ScanFloorplanCard } from "./card.ts";

const TAG = "scan-floorplan-card";
if (!customElements.get(TAG)) customElements.define(TAG, ScanFloorplanCard);

const cards = ((window as any).customCards ??= []) as { type: string }[];
if (!cards.some((c) => c.type === TAG)) {
  cards.push({ type: TAG, name: "Scan floor plan", description: "A scanned home with live lighting" } as { type: string });
}
