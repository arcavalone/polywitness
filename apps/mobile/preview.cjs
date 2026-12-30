// Local by default. LAN requires an explicit choice at launch.
const {spawnSync} = require('node:child_process');
const mode = process.argv[2] === '--lan' ? '--lan' : '--localhost';
const child = spawnSync(process.execPath, [require.resolve('expo/bin/cli'), 'start', '--go', mode], {
  env:{...process.env,EXPO_NO_TELEMETRY:'1',EXPO_PUBLIC_POLYWITNESS_SAMPLES:process.argv.includes('--samples')?'1':'0'},stdio:'inherit'
});
if (child.error) throw child.error;
process.exitCode = child.status ?? 1;
