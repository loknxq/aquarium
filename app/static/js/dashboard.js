document.addEventListener('DOMContentLoaded', async () => {
    try {
        const response = await apiFetch('/api/user');
        if (response.status === 401) {
            window.location.href = '/login';
            return;
        }
        if (!response.ok) throw new Error('Не удалось загрузить профиль');
        document.getElementById('username').textContent = (await response.json()).username;
        document.getElementById('logoutBtn').addEventListener('click', async () => {
            try {
                const result = await apiFetch('/api/logout', {method: 'POST'});
                if (!result.ok) throw new Error(apiErrorMessage(await result.json()));
                window.location.href = '/login';
            } catch (error) {
                alert(error.message);
            }
        });
        await loadAquariums();
    } catch (error) {
        document.getElementById('aquariumsGrid').textContent = error.message;
    }
});

function safePhotoUrl(value) {
    if (typeof value !== 'string') return null;
    if (/^data:image\/(?:png|jpeg|gif|webp);base64,[a-z0-9+/=]+$/i.test(value)) return value;
    try {
        const url = new URL(value);
        return ['http:', 'https:'].includes(url.protocol) ? url.href : null;
    } catch (_) {
        return null;
    }
}

async function loadAquariums() {
    const response = await apiFetch('/api/aquariums');
    const data = await response.json();
    if (!response.ok) throw new Error(apiErrorMessage(data));
    const grid = document.getElementById('aquariumsGrid');
    grid.replaceChildren();
    if (data.length === 0) {
        const empty = document.createElement('div');
        empty.className = 'card';
        empty.textContent = 'У вас пока нет аквариумов. Создайте первый!';
        grid.append(empty);
        return;
    }
    data.forEach(aquarium => {
        const card = document.createElement('div');
        card.className = 'aquarium-card';
        const remove = document.createElement('button');
        remove.className = 'delete-btn';
        remove.textContent = '×';
        remove.setAttribute('aria-label', `Удалить ${aquarium.name}`);
        remove.addEventListener('click', () => deleteAquarium(aquarium.id));
        const link = document.createElement('a');
        link.href = `/aquarium/${encodeURIComponent(aquarium.id)}`;
        const photoUrl = safePhotoUrl(aquarium.photo);
        if (photoUrl) {
            const photo = document.createElement('img');
            photo.src = photoUrl;
            photo.alt = aquarium.name;
            photo.loading = 'lazy';
            photo.referrerPolicy = 'no-referrer';
            photo.className = 'aquarium-photo';
            link.append(photo);
        }
        const title = document.createElement('h3');
        title.textContent = aquarium.name;
        const created = document.createElement('p');
        created.textContent = aquarium.created_at
            ? `Создан: ${new Date(aquarium.created_at).toLocaleDateString('ru-RU')}`
            : 'Дата создания не указана';
        link.append(title, created);
        card.append(remove, link);
        grid.append(card);
    });
}

async function deleteAquarium(id) {
    if (!confirm('Удалить аквариум? Все его замеры будут удалены.')) return;
    try {
        const response = await apiFetch(`/api/aquariums/${encodeURIComponent(id)}`, {method: 'DELETE'});
        if (!response.ok) throw new Error(apiErrorMessage(await response.json()));
        await loadAquariums();
    } catch (error) {
        alert(error.message);
    }
}
