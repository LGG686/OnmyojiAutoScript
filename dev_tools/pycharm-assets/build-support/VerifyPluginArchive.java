import com.intellij.ide.plugins.PluginDescriptorLoader;
import com.intellij.openapi.util.BuildNumber;

import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;

class VerifyPluginArchive {
    public static void main(String[] args) throws Exception {
        Path archive = Path.of(args[0]);
        var descriptor = PluginDescriptorLoader.loadDescriptorFromArtifact(archive, BuildNumber.fromString(args[1]));
        if (descriptor == null || !descriptor.getPluginId().getIdString().equals("dev.onmyoji.assets.preview")) {
            throw new IllegalStateException("PyCharm could not find the Onmyoji Assets descriptor in " + archive);
        }
        Files.move(archive, Path.of(args[2]), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
        System.out.println("PyCharm accepted the plugin descriptor for Onmyoji Assets " + descriptor.getVersion());
    }
}
