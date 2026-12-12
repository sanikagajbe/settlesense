def test_dashboard_and_monitoring_summaries_report_empty_database(client) -> None:
    api_client, _ = client

    dashboard = api_client.get("/api/v1/dashboard/summary")
    monitoring = api_client.get("/api/v1/monitoring/summary")

    assert dashboard.status_code == 200
    assert dashboard.json()["trades_total"] == 0
    assert dashboard.json()["risk_distribution"] == {}
    assert dashboard.json()["notional_by_currency"] == {}
    assert dashboard.json()["simulation_only"] is True
    assert monitoring.status_code == 200
    assert monitoring.json()["database"] == "ok"
    assert monitoring.json()["worker"] == "not_started"
    assert monitoring.json()["outbox"]["pending"] == 0


def test_counterparty_intelligence_routes_use_persisted_synthetic_data(client) -> None:
    api_client, _ = client
    response = api_client.post("/api/v1/simulations", json={"count": 12, "seed": 4321})
    assert response.status_code == 202

    counterparties = api_client.get("/api/v1/counterparties?limit=200")
    assert counterparties.status_code == 200
    rows = counterparties.json()
    assert rows
    first = rows[0]
    assert first["simulation_only"] is True
    assert first["trade_count"] > 0

    trades = api_client.get(f"/api/v1/counterparties/{first['id']}/trades")
    relationships = api_client.get(f"/api/v1/counterparties/{first['id']}/relationships")
    assert trades.status_code == 200
    assert trades.json()
    assert relationships.status_code == 200
    assert relationships.json()["simulation_only"] is True


def test_trade_page_filters_sorts_and_paginates_full_results(client) -> None:
    api_client, _ = client
    response = api_client.post("/api/v1/simulations", json={"count": 18, "seed": 9876})
    assert response.status_code == 202

    first = api_client.get("/api/v1/trades/page?limit=7&offset=0&sort=value_high")
    second = api_client.get("/api/v1/trades/page?limit=7&offset=7&sort=value_high")
    assert first.status_code == second.status_code == 200
    first_page = first.json()
    second_page = second.json()
    assert first_page["total"] == second_page["total"] == 18
    assert len(first_page["items"]) == len(second_page["items"]) == 7
    assert set(row["id"] for row in first_page["items"]).isdisjoint(
        row["id"] for row in second_page["items"]
    )
    values = [float(row["trade_value"]) for row in first_page["items"]]
    assert values == sorted(values, reverse=True)

    filtered = api_client.get("/api/v1/trades/page?side=BUY&limit=100")
    assert filtered.status_code == 200
    assert filtered.json()["total"] > 0
    assert all(row["side"] == "BUY" for row in filtered.json()["items"])
