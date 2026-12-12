import { NAVIGATION, type NavigationGroupConfig, type NavId } from '../components/shell/navigation';

/**
 * Development-preview navigation only. Marks the two implemented preview screens as available and maps
 * them to the `/dev/*` routes. Imported solely by preview modules, so it is excluded from production builds.
 * It defines no production route and no authentication.
 */
export const DEV_ROUTES: Partial<Record<NavId, string>> = {
  overview: '/dev/dashboard-preview',
  import: '/dev/data-import-preview',
};

export const DEV_NAVIGATION: NavigationGroupConfig[] = NAVIGATION.map((group) => ({
  ...group,
  items: group.items.map((item) => ({ ...item, available: item.id in DEV_ROUTES })),
}));
