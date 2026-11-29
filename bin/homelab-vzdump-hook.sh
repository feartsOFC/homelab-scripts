#!/bin/bash
# Hook do vzdump (/etc/vzdump.conf → script:). No fim do job agendado, dispara a cópia para o PC Bruno
# em segundo plano (unidade transitória do systemd), para não segurar o vzdump.
if [ "$1" = "job-end" ]; then
    systemd-run --unit="homelab-copia-windows-$(date +%s)" --no-block --quiet --slice=homelab-copia.slice -p Nice=10 \
        /usr/local/bin/homelab-copia-windows.py
fi
exit 0
