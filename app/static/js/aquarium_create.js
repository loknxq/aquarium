let aquariumId = null;

document.addEventListener('DOMContentLoaded', async function() {
    try {
        const userResponse = await apiFetch('/api/user');
        if (!userResponse.ok) {
            window.location.href = '/login';
            return;
        }
        
        await loadParameters();
        
        document.getElementById('photo_input').addEventListener('change', handlePhotoUpload);
        document.getElementById('createForm').addEventListener('submit', createAquarium);
    } catch (err) {
        window.location.href = '/login';
    }
});

async function loadParameters() {
    const response = await apiFetch('/api/parameters');
    const parameters = await response.json();
    const container = document.getElementById('parameters_checkboxes');
    
    container.replaceChildren();
    parameters.forEach(parameter => {
        const label = document.createElement('label');
        label.className = 'checkbox-item';
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.value = parameter.id;
        checkbox.className = 'param-checkbox';
        label.append(checkbox, document.createTextNode(` ${parameter.display_name} (${parameter.unit})`));
        container.append(label);
    });
}

function handlePhotoUpload(e) {
    const file = e.target.files[0];
    if (file) {
        if (!['image/jpeg', 'image/png', 'image/webp', 'image/gif'].includes(file.type) || file.size > 5 * 1024 * 1024) {
            showError('Выберите PNG, JPEG, GIF или WebP размером до 5 МБ');
            e.target.value = '';
            document.getElementById('photo_base64').value = '';
            document.getElementById('photo_preview').style.display = 'none';
            return;
        }
        const reader = new FileReader();
        reader.onload = function(event) {
            const img = new Image();
            img.onload = function() {
                const canvas = document.createElement('canvas');
                const ctx = canvas.getContext('2d');
                const maxWidth = 300;
                const scale = maxWidth / img.width;
                canvas.width = maxWidth;
                canvas.height = img.height * scale;
                ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
                document.getElementById('photo_base64').value = canvas.toDataURL('image/jpeg', 0.7);
                const preview = document.getElementById('photo_preview');
                preview.src = canvas.toDataURL('image/jpeg', 0.7);
                preview.style.display = 'block';
            };
            img.src = event.target.result;
        };
        reader.readAsDataURL(file);
    }
}

async function createAquarium(e) {
    e.preventDefault();
    
    const selectedParams = Array.from(document.querySelectorAll('.param-checkbox:checked')).map(cb => parseInt(cb.value));
    if (selectedParams.length === 0) {
        showError('Выберите хотя бы один параметр');
        return;
    }
    
    const formData = new URLSearchParams();
    formData.append('name', document.getElementById('name').value);
    formData.append('inhabitants', document.getElementById('inhabitants').value);
    formData.append('photo', document.getElementById('photo_base64').value);
    selectedParams.forEach(p => formData.append('parameters', p));
    
    try {
        const response = await apiFetch('/api/aquariums', {
            method: 'POST',
            body: formData
        });
        const data = await response.json();
        if (response.ok) {
            window.location.href = '/dashboard';
        } else {
            showError(apiErrorMessage(data));
        }
    } catch (err) {
        showError('Ошибка при создании аквариума');
    }
}

function showError(message) {
    const errorDiv = document.getElementById('error');
    errorDiv.textContent = message;
    errorDiv.style.display = 'block';
    setTimeout(() => {
        errorDiv.style.display = 'none';
    }, 3000);
}