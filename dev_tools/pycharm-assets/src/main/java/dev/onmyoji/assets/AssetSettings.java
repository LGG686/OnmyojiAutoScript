package dev.onmyoji.assets;

import com.intellij.codeInsight.daemon.impl.InlayHintsPassFactoryInternal;
import com.intellij.openapi.application.ApplicationManager;
import com.intellij.openapi.components.PersistentStateComponent;
import com.intellij.openapi.components.Service;
import com.intellij.openapi.components.State;
import com.intellij.openapi.components.Storage;
import com.intellij.openapi.options.SearchableConfigurable;
import com.intellij.openapi.project.ProjectManager;

import javax.swing.BoxLayout;
import javax.swing.JCheckBox;
import javax.swing.JComponent;
import javax.swing.JLabel;
import javax.swing.JPanel;

@Service
@State(name = "OnmyojiAssetSettings", storages = @Storage("onmyoji-assets.xml"))
public final class AssetSettings implements PersistentStateComponent<AssetSettings.Options> {
    public static final class Options {
        public boolean popup = true;
        public boolean inline = false;
    }

    private volatile Options state = new Options();

    static Options get() {
        return ApplicationManager.getApplication().getService(AssetSettings.class).getState();
    }

    @Override
    public Options getState() {
        return state;
    }

    @Override
    public void loadState(Options options) {
        state = options;
    }

    public static final class Panel implements SearchableConfigurable {
        private final JCheckBox popup = new JCheckBox("Show asset previews in Quick Documentation");
        private final JCheckBox inline = new JCheckBox("Show inline hints beside asset names");

        @Override
        public String getId() {
            return "dev.onmyoji.assets";
        }

        @Override
        public String getDisplayName() {
            return "Onmyoji Assets";
        }

        @Override
        public JComponent createComponent() {
            JPanel panel = new JPanel();
            panel.setLayout(new BoxLayout(panel, BoxLayout.Y_AXIS));
            panel.add(popup);
            panel.add(inline);
            JLabel help = new JLabel("For mouse hover, also enable Show quick documentation on hover in Code Editing.");
            help.setAlignmentX(JComponent.LEFT_ALIGNMENT);
            panel.add(help);
            reset();
            return panel;
        }

        @Override
        public boolean isModified() {
            return popup.isSelected() != get().popup || inline.isSelected() != get().inline;
        }

        @Override
        public void apply() {
            Options options = new Options();
            options.popup = popup.isSelected();
            options.inline = inline.isSelected();
            boolean inlineChanged = options.inline != get().inline;
            ApplicationManager.getApplication().getService(AssetSettings.class).loadState(options);
            if (inlineChanged) {
                for (var project : ProjectManager.getInstance().getOpenProjects()) {
                    InlayHintsPassFactoryInternal.Companion.restartDaemonUpdatingHints(
                        project, "Onmyoji Assets inline hints changed");
                }
            }
        }

        @Override
        public void reset() {
            popup.setSelected(get().popup);
            inline.setSelected(get().inline);
        }
    }
}
