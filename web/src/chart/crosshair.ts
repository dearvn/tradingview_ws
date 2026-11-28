/** Tiny pub/sub to mirror the crosshair time across panes. */
export type CrosshairBus = {
  publish(from: string, time: number | null): void;
  subscribe(id: string, fn: (time: number | null) => void): () => void;
  enabled: boolean;
};

export function createCrosshairBus(): CrosshairBus {
  const subs = new Map<string, (t: number | null) => void>();
  const bus: CrosshairBus = {
    enabled: true,
    publish(from, time) {
      if (!bus.enabled) return;
      subs.forEach((fn, id) => { if (id !== from) fn(time); });
    },
    subscribe(id, fn) {
      subs.set(id, fn);
      return () => { subs.delete(id); };
    },
  };
  return bus;
}
