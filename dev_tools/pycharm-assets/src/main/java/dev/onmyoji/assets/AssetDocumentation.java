package dev.onmyoji.assets;

import com.intellij.model.Pointer;
import com.intellij.openapi.util.text.StringUtil;
import com.intellij.openapi.vfs.VirtualFile;
import com.intellij.platform.backend.documentation.DocumentationResult;
import com.intellij.platform.backend.documentation.DocumentationTarget;
import com.intellij.platform.backend.documentation.DocumentationTargetProvider;
import com.intellij.platform.backend.presentation.TargetPresentation;
import com.intellij.psi.PsiFile;
import com.intellij.psi.SmartPointerManager;
import com.intellij.psi.SmartPsiElementPointer;
import com.jetbrains.python.psi.PyTargetExpression;

import java.util.ArrayList;
import java.util.List;

public final class AssetDocumentation implements DocumentationTargetProvider {
    @Override
    public List<? extends DocumentationTarget> documentationTargets(PsiFile file, int offset) {
        if (!AssetSettings.get().popup) {
            return List.of();
        }
        PyTargetExpression definition = Asset.resolve(Asset.at(file.findElementAt(offset)));
        return Asset.from(definition) == null ? List.of()
            : List.of(new Target(SmartPointerManager.createPointer(definition)));
    }

    private record Target(SmartPsiElementPointer<PyTargetExpression> definition) implements DocumentationTarget {
        @Override
        public Pointer<? extends DocumentationTarget> createPointer() {
            return () -> definition.getElement() == null ? null : new Target(definition);
        }

        @Override
        public TargetPresentation computePresentation() {
            PyTargetExpression element = definition.getElement();
            String name = element == null ? null : element.getName();
            return TargetPresentation.builder(name == null ? "Onmyoji asset" : name).presentation();
        }

        @Override
        public DocumentationResult computeDocumentation() {
            Asset asset = Asset.from(definition.getElement());
            if (asset == null || !AssetSettings.get().popup) {
                return null;
            }
            StringBuilder html = new StringBuilder("<div class='definition'><pre>")
                .append(escape(asset.name())).append(" · ").append(escape(asset.inlineLabel()))
                .append("</pre></div><div class='content'>");
            List<VirtualFile> imageFiles = new ArrayList<>();
            List<String> paths = asset.images();
            for (int i = 0; i < Math.min(paths.size(), 3); i++) {
                String path = paths.get(i);
                imageFiles.add(asset.imageFile(path));
                String normalized = path.replace('\\', '/');
                String filename = normalized.substring(normalized.lastIndexOf('/') + 1);
                html.append("<p><b>").append(escape(filename)).append("</b><br>")
                    .append("<span id='asset-").append(i).append("'></span></p>");
            }
            if (paths.size() > 3) {
                html.append("<p>").append(paths.size()).append(" image entries total</p>");
            }
            html.append("<table class='sections'>");
            asset.arguments().forEach((name, value) -> html.append("<tr><td class='section'>")
                .append(escape(name)).append("</td><td><code>").append(escape(value.getText()))
                .append("</code></td></tr>"));
            String body = html.append("</table></div>").toString();
            if (imageFiles.isEmpty()) {
                return DocumentationResult.documentation(body);
            }
            return DocumentationResult.asyncDocumentation(() -> {
                String rendered = body;
                for (int i = 0; i < imageFiles.size(); i++) {
                    String image = AssetImages.popup(imageFiles.get(i));
                    String placeholder = "<span id='asset-" + i + "'></span>";
                    rendered = rendered.replace(placeholder, image == null
                        ? "<i>Preview unavailable</i>" : "<img src='" + image + "'>");
                }
                return DocumentationResult.documentation(rendered);
            });
        }
    }

    private static String escape(String value) {
        return StringUtil.escapeXmlEntities(value);
    }
}
