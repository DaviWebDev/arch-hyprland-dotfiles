# Variantes de desenvolvimento do Hyprtab

O código ativo inclui as duas alterações desenvolvidas após o teste de
renderização. Nas árvores de fontes que foram comparadas, as variantes do
Hyprtab diferiam no arquivo `plugins/hyprtab/src/main.cpp`.

| Variante | Comportamento ao confirmar uma janela |
| --- | --- |
| `render.patch` | Foca a janela pelo caminho padrão do Hyprtab |
| `restore.patch` | Restaura uma janela minimizada antes de focar, quando há pelo menos duas candidatas |
| Código ativo | Também permite restaurar a única candidata quando ela está minimizada |

Os patches são independentes e partem do `main.cpp` ativo na versão que
introduziu este diretório. O caminho para o helper na variante de restauração foi
adaptado para usar XDG. Use uma árvore descartável para reproduzir a variante
e verifique o patch antes de aplicá-lo.

```sh
git apply --check historico/hyprtab/restore.patch
git apply historico/hyprtab/restore.patch
```

O binário em `hyprtab-restore-test` também servia para o rollback do script de
ativação antigo. Preserve esse diretório se ainda usar aquele script.
