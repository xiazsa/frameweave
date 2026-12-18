import {StorageButton} from "@/pages/storage/personal";
import { Keyboard, HardDrive } from "lucide-react";

import { AnimatedThemeToggler } from "@/components/ui/animated-theme-toggler";
import { useThemeStore } from "@/stores/use-theme-store";
import { canvasThemes } from "@/lib/canvas-theme";

type UserStatusActionsProps = {
    showConfig?: boolean;
    variant?: "default" | "canvas";
    onOpenShortcuts?: () => void;
    onOpenPlugins?: () => void;
};

export function UserStatusActions({ variant = "default", onOpenShortcuts }: UserStatusActionsProps) {
    const theme = useThemeStore(state => state.theme);
    const setTheme = useThemeStore(state => state.setTheme);
    const iconClass = "inline-flex size-8 shrink-0 items-center justify-center rounded-xl text-foreground transition-colors hover:bg-accent [&_svg]:size-4";
    const style = variant === "canvas" ? { color: canvasThemes[theme].node.text } : undefined;
    return <div className="inline-flex shrink-0 items-center gap-1">
        <StorageButton className={iconClass} style={style} aria-label="存储空间" title="存储空间"><HardDrive /></StorageButton>
        <AnimatedThemeToggler theme={theme} onThemeChange={setTheme} className={iconClass} style={style} aria-label={theme === "dark" ? "切换到浅色主题" : "切换到深色主题"} />
        {onOpenShortcuts && <button type="button" className={iconClass} style={style} onClick={onOpenShortcuts} aria-label="快捷键" title="快捷键"><Keyboard /></button>}
    </div>;
}
