import { useEffect, useState } from "react";
import { useBots } from "../api/hooks";
import { useAuth } from "./auth";

/** The bot selected for Knowledge/Playground, remembered per organization. */
export function useCurrentBot() {
  const { orgId } = useAuth();
  const key = `sb.bot.${orgId}`;
  const bots = useBots(orgId);
  const [botId, setBotIdState] = useState<string | null>(() => localStorage.getItem(key));

  useEffect(() => {
    setBotIdState(localStorage.getItem(key));
  }, [key]);
  useEffect(() => {
    const items = bots.data?.items;
    if (items && (!botId || !items.some((b) => b.id === botId))) setBotId(items[0]?.id ?? null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bots.data]);

  function setBotId(id: string | null) {
    if (id) localStorage.setItem(key, id);
    else localStorage.removeItem(key);
    setBotIdState(id);
  }
  return { botId, setBotId, bots: bots.data?.items ?? [], bot: bots.data?.items.find((b) => b.id === botId) ?? null, loading: bots.isLoading };
}
