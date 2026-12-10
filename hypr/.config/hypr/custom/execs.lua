-- Desbloqueio automático do KWallet
hl.on("hyprland.start", function()
    hl.exec_cmd("/usr/lib/pam_kwallet_init")
end)
