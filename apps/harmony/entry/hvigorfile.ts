import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import type { HvigorPlugin } from '@ohos/hvigor';
import { hapTasks } from '@ohos/hvigor-ohos-plugin';

// API 26 restool can downsample both launcher layers to 512 px and introduce
// transparency in the solid background. Preserve the original PNGs at packaging.
const launcherIcons: HvigorPlugin = {
  pluginId: 'xinban.launcher-icons',
  apply(node) {
    node.registerTask({
      name: 'preserveLauncherIcons',
      dependencies: ['default@CompileResource'],
      postDependencies: ['default@PackageHap'],
      run({ modulePath }) {
        const source = join(modulePath, '../AppScope/resources/base/media');
        const compiled = join(modulePath, 'build/default/intermediates/res/default/resources/base/media');
        for (const name of ['icon_background.png', 'icon_foreground.png']) {
          const png = readFileSync(join(source, name));
          if (png.readUInt32BE(16) !== 1024 || png.readUInt32BE(20) !== 1024) {
            throw new Error(`${name} must be 1024 x 1024`);
          }
          const dest = join(compiled, name);
          if (!readFileSync(dest).equals(png)) {
            writeFileSync(dest, png);
          }
        }
      }
    });
  }
};

export default { system: hapTasks, plugins: [launcherIcons] };
