"""Pure shared football math. No providers, HTTP, persistence or credentials.\n\nExtracted unchanged from the legacy ESPN class for API-Football and historical\ncompatibility. Provider retirement must not change existing probabilities.\n"""\nfrom math import exp, factorial\n\n\nclass ModeloGolosBase:\n    @staticmethod
    def _ultimos_time(partidas, team_id, local=None, limite=8):
        encontrados = []
        for p in partidas:
            if team_id not in (p["casa_id"], p["fora_id"]):
                continue
            if local == "casa" and p["casa_id"] != team_id:
                continue
            if local == "fora" and p["fora_id"] != team_id:
                continue
            if p["casa_id"] == team_id:
                gf, ga = p["golos_casa"], p["golos_fora"]
                venue = "casa"
            else:
                gf, ga = p["golos_fora"], p["golos_casa"]
                venue = "fora"
            encontrados.append({"gf": gf, "ga": ga, "local": venue, "timestamp": p["timestamp"]})
            if len(encontrados) >= limite:
                break
        return encontrados

    @staticmethod
    def _media(valores):
        return sum(valores) / len(valores) if valores else 0.0

    @staticmethod
    def _ppg(amostra):
        if not amostra:
            return 0.0
        pontos = sum(3 if x["gf"] > x["ga"] else 1 if x["gf"] == x["ga"] else 0 for x in amostra)
        return pontos / len(amostra)

    @staticmethod
    def _shrink(total_golos, n, baseline, pseudo=3.0):
        return (float(total_golos) + pseudo * baseline) / (float(n) + pseudo)

    @staticmethod
    def _poisson(k, lamb):
        return exp(-lamb) * (lamb ** k) / factorial(k)

    @classmethod
    def _probabilidades(cls, lambda_casa, lambda_fora):
        max_golos = 10
        pc = [cls._poisson(i, lambda_casa) for i in range(max_golos + 1)]
        pf = [cls._poisson(i, lambda_fora) for i in range(max_golos + 1)]
        total_massa = sum(pc) * sum(pf)
        if total_massa <= 0:
            return None

        casa = empate = fora = over15 = over25 = over35 = btts = 0.0
        for i, pi in enumerate(pc):
            for j, pj in enumerate(pf):
                p = (pi * pj) / total_massa
                if i > j:
                    casa += p
                elif i == j:
                    empate += p
                else:
                    fora += p
                if i + j >= 2:
                    over15 += p
                if i + j >= 3:
                    over25 += p
                if i + j >= 4:
                    over35 += p
                if i > 0 and j > 0:
                    btts += p
        return {
            "Vitória Casa": casa,
            "Vitória Fora": fora,
            "Empate": empate,
            "1X (Casa ou Empate)": casa + empate,
            "X2 (Empate ou Fora)": fora + empate,
            "Over 1.5 Golos": over15,
            "Over 2.5 Golos": over25,
            "Over 3.5 Golos": over35,
            "Under 2.5 Golos": 1.0 - over25,
            "Under 3.5 Golos": 1.0 - over35,
            "Ambas Marcam": btts,
        }

