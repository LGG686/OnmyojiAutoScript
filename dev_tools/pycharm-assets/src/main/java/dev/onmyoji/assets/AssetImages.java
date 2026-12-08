package dev.onmyoji.assets;

import com.intellij.openapi.util.Key;
import com.intellij.openapi.vfs.VirtualFile;

import javax.imageio.ImageIO;
import javax.imageio.stream.MemoryCacheImageInputStream;
import java.awt.Graphics2D;
import java.awt.RenderingHints;
import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.Base64;

final class AssetImages {
    private static final int MAX_PIXELS = 4_000_000;
    private record Preview(long stamp, String popup, BufferedImage inline) {}
    private static final Key<Preview> PREVIEW = Key.create("onmyoji.asset.preview");

    static BufferedImage inline(VirtualFile file) {
        Preview preview = read(file);
        return preview == null ? null : preview.inline;
    }

    static String popup(VirtualFile file) {
        Preview preview = read(file);
        return preview == null ? null : preview.popup;
    }

    private static Preview read(VirtualFile file) {
        if (file == null || !file.isValid() || file.getLength() > 8 * 1024 * 1024) {
            return null;
        }
        long stamp = file.getModificationStamp();
        Preview preview = file.getUserData(PREVIEW);
        if (preview == null || preview.stamp != stamp) {
            try (InputStream stream = file.getInputStream()) {
                BufferedImage original = decode(stream);
                preview = original == null ? new Preview(stamp, null, null)
                    : new Preview(stamp, pngDataUrl(scale(original, 360, 220)), scale(original, 48, 14));
            } catch (IOException ignored) {
                preview = new Preview(stamp, null, null);
            }
            file.putUserData(PREVIEW, preview);
        }
        return preview;
    }

    static BufferedImage decode(InputStream stream) throws IOException {
        try (var input = new MemoryCacheImageInputStream(stream)) {
            var readers = ImageIO.getImageReaders(input);
            if (!readers.hasNext()) {
                return null;
            }
            var reader = readers.next();
            try {
                reader.setInput(input, true, true);
                int width = reader.getWidth(0);
                int height = reader.getHeight(0);
                if (width <= 0 || height <= 0 || (long) width * height > MAX_PIXELS) {
                    return null;
                }
                return reader.read(0);
            } finally {
                reader.dispose();
            }
        }
    }

    private static String pngDataUrl(BufferedImage image) throws IOException {
        var bytes = new ByteArrayOutputStream();
        return ImageIO.write(image, "png", bytes)
            ? "data:image/png;base64," + Base64.getEncoder().encodeToString(bytes.toByteArray()) : null;
    }

    private static BufferedImage scale(BufferedImage source, int maxWidth, int maxHeight) {
        double ratio = Math.min(1, Math.min((double) maxWidth / source.getWidth(),
            (double) maxHeight / source.getHeight()));
        if (ratio == 1) {
            return source;
        }
        int width = Math.max(1, (int) Math.round(source.getWidth() * ratio));
        int height = Math.max(1, (int) Math.round(source.getHeight() * ratio));
        BufferedImage result = new BufferedImage(width, height, BufferedImage.TYPE_INT_ARGB);
        Graphics2D graphics = result.createGraphics();
        try {
            graphics.setRenderingHint(RenderingHints.KEY_INTERPOLATION, RenderingHints.VALUE_INTERPOLATION_BILINEAR);
            graphics.drawImage(source, 0, 0, width, height, null);
        } finally {
            graphics.dispose();
        }
        return result;
    }
}
