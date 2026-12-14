package dev.onmyoji.assets;

import com.intellij.codeInsight.hints.*;
import com.intellij.codeInsight.hints.presentation.InlayPresentation;
import com.intellij.openapi.editor.Editor;
import com.intellij.psi.PsiElement;
import com.intellij.psi.PsiFile;
import com.jetbrains.python.psi.PyReferenceExpression;
import com.jetbrains.python.psi.PyTargetExpression;

import javax.swing.ImageIcon;
import javax.swing.JPanel;
import java.awt.image.BufferedImage;
import java.util.List;

public final class AssetInlays implements InlayHintsProvider<NoSettings> {
    @Override
    public InlayHintsCollector getCollectorFor(
            PsiFile file, Editor editor, NoSettings settings, InlayHintsSink sink) {
        if (!AssetSettings.get().inline) {
            return (element, currentEditor, currentSink) -> false;
        }
        return new FactoryInlayHintsCollector(editor) {
            @Override
            public boolean collect(PsiElement element, Editor currentEditor, InlayHintsSink currentSink) {
                PsiElement anchor;
                if (element instanceof PyReferenceExpression ref) {
                    var nameNode = ref.getNameElement();
                    anchor = nameNode == null ? null : nameNode.getPsi();
                } else if (element instanceof PyTargetExpression target) {
                    anchor = target.getNameIdentifier();
                } else {
                    return true;
                }
                Asset asset = anchor == null ? null : Asset.from(Asset.resolve(element));
                if (asset == null) {
                    return true;
                }
                List<String> paths = asset.images();
                BufferedImage image = paths.isEmpty() ? null
                    : AssetImages.inline(asset.imageFile(paths.getFirst()));
                InlayPresentation hint = getFactory().smallText(asset.inlineLabel());
                if (image != null) {
                    hint = getFactory().seq(hint, getFactory().inset(
                        getFactory().icon(new ImageIcon(image)), 4, 0, 0, 0));
                }
                currentSink.addInlineElement(anchor.getTextRange().getEndOffset(), true,
                    getFactory().inset(hint, 4, 4, 0, 0), false);
                return true;
            }
        };
    }

    @Override
    public NoSettings createSettings() {
        return new NoSettings();
    }

    @Override
    public String getName() {
        return "Onmyoji Assets";
    }

    @Override
    public SettingsKey<NoSettings> getKey() {
        return new SettingsKey<>("onmyoji.assets.inline");
    }

    @Override
    public String getPreviewText() {
        return null;
    }

    @Override
    public boolean isVisibleInSettings() {
        return false;
    }

    @Override
    public ImmediateConfigurable createConfigurable(NoSettings settings) {
        return listener -> new JPanel();
    }
}
