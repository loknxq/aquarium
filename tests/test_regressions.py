"""Regression tests for the concrete defects found during the initial review."""

import json
from datetime import date

import pytest
from sqlalchemy import select

from app.models.measurement import Measurement
from app.models.aquarium import AquariumParameter, Parameter


@pytest.fixture
async def populated_tank(db_session, test_aquarium_with_params, test_parameters):
    db_session.add(
        Measurement(
            aquarium_id=test_aquarium_with_params.id,
            parameter_id=test_parameters[0].id,
            date=date(2026, 1, 1),
            value=30,
        )
    )
    await db_session.commit()
    return test_aquarium_with_params


READ_PATHS = [
    "/api/aquariums/{id}/measurements",
    "/api/aquariums/{id}/measurements_pivot",
    "/api/recommendations/{id}",
]


@pytest.mark.parametrize("path", READ_PATHS)
@pytest.mark.parametrize("actor,status", [("anonymous", 401), ("other", 404), ("owner", 200)])
async def test_private_read_access(client, test_user, test_user2, populated_tank, path, actor, status):
    if actor != "anonymous":
        username, password = (
            (test_user.username, "testpass123")
            if actor == "owner" else (test_user2.username, "testpass456")
        )
        login = await client.post("/api/login", data={"username": username, "password": password})
        assert login.status_code == 200
    response = await client.get(path.format(id=populated_tank.id))
    assert response.status_code == status, response.text
    if actor == "owner":
        data = response.json()
        if path.endswith("/measurements"):
            assert data[0]["value"] == 30
        elif path.endswith("/measurements_pivot"):
            assert data["data"][0]["temperature"] == 30
        else:
            assert data["has_issues"] is True
    else:
        assert "30" not in response.text


@pytest.mark.parametrize("path", READ_PATHS)
async def test_missing_private_resource_returns_404(owner_client, path):
    response = await owner_client.get(path.format(id=999999))
    assert response.status_code == 404


@pytest.mark.parametrize("endpoint", ["measurements", "measurements_pivot"])
@pytest.mark.parametrize(
    "query",
    [
        "start_date=bad",
        "end_date=2026-02-30",
        "start_date=2026-1-1",
        "start_date=2026-03-01&end_date=2026-01-01",
    ],
)
async def test_invalid_date_filter_is_client_error(owner_client, populated_tank, endpoint, query):
    response = await owner_client.get(f"/api/aquariums/{populated_tank.id}/{endpoint}?{query}")
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("day", ["bad", "2026-02-30", "2026-1-1"])
async def test_invalid_measurement_date_never_becomes_today(owner_client, populated_tank, day):
    response = await owner_client.post(
        f"/api/aquariums/{populated_tank.id}/measurements",
        data={"date_str": day, "values": '{"temperature":25}'},
    )
    assert response.status_code == 422, response.text
    rows = (await owner_client.get(f"/api/aquariums/{populated_tank.id}/measurements")).json()
    assert len(rows) == 1
    assert rows[0]["date"] == "2026-01-01"


@pytest.mark.parametrize(
    "payload",
    [
        "not-json", "[]", "null", "123", '"text"', "{}",
        '{"ph":NaN}', '{"ph":Infinity}', '{"ph":-Infinity}',
        '{"ph":"nan"}', '{"ph":"inf"}', '{"ph":true}',
        '{"ph":null}', '{"unknown":1}', '{"ph":15}', '{"temperature":45.1}',
    ],
)
async def test_invalid_values_rejected(owner_client, populated_tank, payload):
    response = await owner_client.post(
        f"/api/aquariums/{populated_tank.id}/measurements",
        data={"date_str": "2026-01-02", "values": payload},
    )
    assert response.status_code == 400, response.text
    rows = (await owner_client.get(f"/api/aquariums/{populated_tank.id}/measurements")).json()
    assert len(rows) == 1


@pytest.mark.parametrize("temperature", [0, 45])
async def test_temperature_boundaries_match_shared_validator(owner_client, populated_tank, temperature):
    response = await owner_client.post(
        f"/api/aquariums/{populated_tank.id}/measurements",
        data={"date_str": "2026-01-02", "values": json.dumps({"temperature": temperature})},
    )
    assert response.status_code == 200, response.text


async def test_unselected_parameter_is_rejected(owner_client, populated_tank, test_parameters, db_session):
    link = (await db_session.execute(
        select(AquariumParameter).where(
            AquariumParameter.aquarium_id == populated_tank.id,
            AquariumParameter.parameter_id == test_parameters[1].id,
        )
    )).scalar_one()
    await db_session.delete(link)
    await db_session.commit()
    response = await owner_client.post(
        f"/api/aquariums/{populated_tank.id}/measurements",
        data={"date_str": "2026-01-02", "values": '{"ph":7}'},
    )
    assert response.status_code == 400


async def test_salinity_preserves_specific_gravity(owner_client, populated_tank, db_session):
    salinity = Parameter(name="salinity", display_name="Солёность", unit="SG")
    db_session.add(salinity)
    await db_session.flush()
    db_session.add(AquariumParameter(aquarium_id=populated_tank.id, parameter_id=salinity.id))
    await db_session.commit()

    url = f"/api/aquariums/{populated_tank.id}"
    saved = await owner_client.post(
        f"{url}/measurements",
        data={"date_str": "2026-01-02", "values": '{"salinity":1.025}'},
    )
    assert saved.status_code == 200, saved.text
    history = await owner_client.get(f"{url}/measurements_pivot?parameters=salinity")
    assert history.status_code == 200
    assert history.json()["data"] == [{"date": "2026-01-02", "salinity": 1.025}]
    export = await owner_client.get(f"{url}/export")
    assert export.status_code == 200
    assert "1.025,SG" in export.text


@pytest.mark.parametrize("day", ["2026-01-01", "2026-01-02"])
async def test_invalid_batch_does_not_partially_update_or_insert(owner_client, populated_tank, day):
    response = await owner_client.post(
        f"/api/aquariums/{populated_tank.id}/measurements",
        data={"date_str": day, "values": '{"temperature":25,"ph":99}'},
    )
    assert response.status_code == 400
    rows = (await owner_client.get(f"/api/aquariums/{populated_tank.id}/measurements")).json()
    assert len(rows) == 1
    assert rows[0]["value"] == 30
    assert rows[0]["date"] == "2026-01-01"


async def test_other_user_cannot_write_export_or_delete(client, populated_tank, test_user2):
    response = await client.post(
        "/api/login", data={"username": test_user2.username, "password": "testpass456"}
    )
    assert response.status_code == 200
    write = await client.post(
        f"/api/aquariums/{populated_tank.id}/measurements",
        data={"date_str": "2026-01-01", "values": '{"temperature":25}'},
    )
    assert write.status_code == 404
    assert (await client.get(f"/api/aquariums/{populated_tank.id}/export")).status_code == 404
    assert (await client.delete(f"/api/aquariums/{populated_tank.id}")).status_code == 404
    await client.post("/api/logout")
    await client.post("/api/login", data={"username": "testuser", "password": "testpass123"})
    rows = (await client.get(f"/api/aquariums/{populated_tank.id}/measurements")).json()
    assert len(rows) == 1
    assert rows[0]["value"] == 30


async def test_delete_cascades_to_measurements(owner_client, populated_tank, db_session):
    assert (await owner_client.delete(f"/api/aquariums/{populated_tank.id}")).status_code == 200
    remaining = (await db_session.execute(
        select(Measurement).where(Measurement.aquarium_id == populated_tank.id)
    )).scalars().all()
    assert remaining == []
