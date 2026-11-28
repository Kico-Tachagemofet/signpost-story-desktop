'use strict';

const fs = require('node:fs');
const path = require('node:path');

// The private profile is an optional, local source binding. Test hosts never
// inherit this author's profile; their fixtures supply their own source.
function withSpiritSources(settings, appDir, env = process.env) {
  if (env.DND_APP_TESTING === '1' || settings.spirit?.sources?.profile_dir !== undefined) return settings;
  const filename = path.join(appDir, '.local', 'spirit-sources.json');
  if (!fs.existsSync(filename)) return settings;
  const stat = fs.statSync(filename);
  if (!stat.isFile() || stat.size > 16384) throw Object.assign(new Error('本地符号资料设置需要检查'), { code: 'SPIRIT_SOURCE_CONFIG' });
  let source;
  try { source = JSON.parse(fs.readFileSync(filename, 'utf8').replace(/^\uFEFF/, '')); }
  catch { throw Object.assign(new Error('本地符号资料设置需要检查'), { code: 'SPIRIT_SOURCE_CONFIG' }); }
  const profile = source?.profile_dir;
  if (typeof profile !== 'string' || !path.isAbsolute(profile) || profile.includes('\0') || profile.length > 4096) {
    throw Object.assign(new Error('本地通道资料路径需要检查'), { code: 'SPIRIT_SOURCE_CONFIG' });
  }
  return { ...settings, spirit: { ...settings.spirit, sources: { profile_dir: profile } } };
}

module.exports = { withSpiritSources };
