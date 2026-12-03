import type { Asset, Version } from './api';

export function preferred(asset: Asset) {
  return asset.versions.find(version => version.id === asset.adoption.version_id) ?? asset.versions.at(-1)!;
}

export function versionLabel(asset: Asset, version: Version) {
  if (!version.parent_id && !version.work_id) return '原图';
  return '候选 ' + (asset.versions.filter(item => item.parent_id || item.work_id).findIndex(item => item.id === version.id) + 1);
}

export function pendingCandidate(asset: Asset) {
  const latest = asset.versions.at(-1);
  return latest && latest.id !== asset.adoption.version_id && (latest.parent_id || latest.work_id) ? latest : undefined;
}

export function mediaName(version: Version) {
  if (version.media_kind === 'video') return '视频';
  if (Array.isArray(version.manifest?.frames) || Array.isArray(version.manifest?.clips) || Array.isArray(version.manifest?.native_clips)) return '动画序列';
  return ({ terrain: '地形图集', effect: '特效', ui: '界面素材', background: '场景图' } as Record<string, string>)[String(version.manifest?.kind)] ?? '图像';
}

export function assetSearchText(asset: Asset) {
  const versions = asset.versions.flatMap(version => {
    const clips = version.manifest?.clips ?? version.manifest?.native_clips;
    return [version.title, ...(Array.isArray(clips) ? clips.flatMap(clip => [clip.name, clip.action, clip.direction]) : [])];
  });
  return [asset.name, asset.group_name, asset.slot, ...(asset.tags ?? []), ...versions].filter(Boolean).join(' ').toLocaleLowerCase();
}
