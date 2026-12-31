/** Installing a new version is Decky's work: it asks the user in its own dialog, downloads, compares the checksum and replaces the plugin.
 *  The call is the one Decky's own store uses, not part of its interface for plugins, so a Decky without it gets the page instead. */
import { Navigation } from "@decky/ui";

export type Release = { version: string; url: string; sha256: string };
export type Update = { installed: string; reached: boolean; new: Release | null; from?: string };         // from: a computer of the developer mode instead of GitHub

const PAGE = "https://github.com/rewulff/deck-o-tron/releases/latest";
const UPDATE = 2;       // Decky's PluginInstallType

/** After an update Decky goes on showing the page of the old version. Back to its list, so that the next look is at the new one. */
export function closeOldPage(): void {
  const decky = (window as any).DeckyPluginLoader?.deckyState;
  if (decky?.publicState?.().activePlugin?.name === "Deck-o-Tron") decky.closeActivePlugin?.();
}

export async function install({ version, url, sha256 }: Release): Promise<void> {
  try {
    await (window as any).DeckyBackend.call("utilities/install_plugin", url, "Deck-o-Tron", version, sha256, UPDATE);
  } catch (error) {
    console.error("Deck-o-Tron", error);
    Navigation.NavigateToExternalWeb(PAGE);
  }
}
