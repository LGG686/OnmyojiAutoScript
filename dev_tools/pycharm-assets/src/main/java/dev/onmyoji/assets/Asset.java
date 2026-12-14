package dev.onmyoji.assets;

import com.intellij.openapi.project.DumbService;
import com.intellij.openapi.project.ProjectUtil;
import com.intellij.openapi.roots.ProjectFileIndex;
import com.intellij.openapi.vfs.VfsUtilCore;
import com.intellij.openapi.vfs.VirtualFile;
import com.intellij.psi.PsiElement;
import com.jetbrains.python.psi.*;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

record Asset(String name, String type, Map<String, PyExpression> arguments, VirtualFile root) {
    private static final Set<String> TYPES = Set.of(
        "RuleImage", "RuleClick", "RuleLongClick", "RuleSwipe", "RuleOcr", "RuleList");
    private static final Pattern ASSET_NAME = Pattern.compile("[ICOSL]+_[A-Z0-9_]+");
    private static final String[] ARROWS = {"→", "↘", "↓", "↙", "←", "↖", "↑", "↗"};

    static PyTargetExpression resolve(PsiElement element) {
        if (element instanceof PyTargetExpression target) {
            return target;
        }
        if (!(element instanceof PyReferenceExpression reference)
                || reference.getName() == null
                || !ASSET_NAME.matcher(reference.getName()).matches()
                || DumbService.isDumb(element.getProject())) {
            return null;
        }
        return reference.getReference().resolve() instanceof PyTargetExpression target ? target : null;
    }

    static PsiElement at(PsiElement leaf) {
        for (PsiElement element = leaf; element != null; element = element.getParent()) {
            if (element instanceof PyReferenceExpression ref && ref.getNameElement() == leaf.getNode()) {
                return ref;
            }
            if (element instanceof PyTargetExpression target && target.getNameIdentifier() == leaf) {
                return target;
            }
        }
        return null;
    }

    static Asset from(PyTargetExpression target) {
        if (target == null || target.getName() == null) {
            return null;
        }
        VirtualFile file = target.getContainingFile().getVirtualFile();
        if (file == null || !file.getName().equals("assets.py")
                || !(target.findAssignedValue() instanceof PyCallExpression call)
                || !(call.getCallee() instanceof PyReferenceExpression callee)
                || callee.getName() == null || !TYPES.contains(callee.getName())) {
            return null;
        }
        VirtualFile root = ProjectUtil.guessProjectDir(target.getProject());
        VirtualFile contentRoot = ProjectFileIndex.getInstance(target.getProject()).getContentRootForFile(file);
        if (contentRoot != null && contentRoot.findChild("tasks") != null) {
            root = contentRoot;
        }
        Map<String, PyExpression> arguments = new LinkedHashMap<>();
        for (PyExpression argument : call.getArguments()) {
            if (argument instanceof PyKeywordArgument keyword && keyword.getValueExpression() != null) {
                arguments.put(keyword.getKeyword(), keyword.getValueExpression());
            }
        }
        return new Asset(target.getName(), callee.getName(), arguments, root);
    }

    static String literal(PyExpression expression) {
        return expression instanceof PyStringLiteralExpression string && !string.isInterpolated()
            ? string.getStringValue() : null;
    }

    List<String> images() {
        if (type.equals("RuleImage")) {
            String path = literal(arguments.get("file"));
            return path == null ? List.of() : List.of(path);
        }
        String folder = literal(arguments.get("folder"));
        if (!type.equals("RuleList") || !"image".equals(literal(arguments.get("mode")))
                || folder == null || !(arguments.get("array") instanceof PyListLiteralExpression list)) {
            return List.of();
        }
        List<String> paths = new ArrayList<>();
        for (PyExpression item : list.getElements()) {
            String name = literal(item);
            if (name != null) {
                paths.add(folder + "/" + name + ".png");
            }
        }
        return paths;
    }

    VirtualFile imageFile(String path) {
        if (root == null || !root.isInLocalFileSystem()) {
            return null;
        }
        String relative = path.replace('\\', '/');
        if (relative.isBlank() || relative.startsWith("/") || relative.contains(":")
                || relative.indexOf('\0') >= 0 || List.of(relative.split("/")).contains("..")) {
            return null;
        }
        if (relative.startsWith("./")) {
            relative = relative.substring(2);
        }
        VirtualFile file = root.findFileByRelativePath(relative);
        if (file == null || file.isDirectory() || !file.isValid()) {
            return null;
        }
        VirtualFile canonicalRoot = root.getCanonicalFile();
        VirtualFile canonicalFile = file.getCanonicalFile();
        return canonicalRoot != null && canonicalFile != null
            && VfsUtilCore.isAncestor(canonicalRoot, canonicalFile, true) ? canonicalFile : null;
    }

    String swipeDirection() {
        if (!type.equals("RuleSwipe")) {
            return "";
        }
        double[] start = center(arguments.get("roi_front"));
        double[] end = center(arguments.get("roi_back"));
        if (start == null || end == null) {
            return "";
        }
        return direction(end[0] - start[0], end[1] - start[1]);
    }

    static String direction(double dx, double dy) {
        if (dx == 0 && dy == 0) {
            return "·";
        }
        return ARROWS[Math.floorMod(Math.round(Math.atan2(dy, dx) / (Math.PI / 4)), ARROWS.length)];
    }

    private static double[] center(PyExpression expression) {
        while (expression instanceof PyParenthesizedExpression parenthesized) {
            expression = parenthesized.getContainedExpression();
        }
        if (!(expression instanceof PyTupleExpression tuple) || tuple.getElements().length != 4) {
            return null;
        }
        PyExpression[] elements = tuple.getElements();
        double[] values = new double[4];
        for (int i = 0; i < values.length; i++) {
            try {
                values[i] = Integer.parseInt(elements[i].getText());
            } catch (NumberFormatException ignored) {
                return null;
            }
        }
        return new double[]{values[0] + values[2] / 2, values[1] + values[3] / 2};
    }

    String inlineLabel() {
        String direction = swipeDirection();
        return switch (type) {
            case "RuleImage" -> "Image";
            case "RuleClick" -> "Click";
            case "RuleLongClick" -> "Long click";
            case "RuleSwipe" -> direction.isEmpty() ? "Swipe" : "Swipe " + direction;
            case "RuleOcr" -> "OCR";
            case "RuleList" -> "List";
            default -> type;
        };
    }
}
