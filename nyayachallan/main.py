<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>NyayaChallan — Smart Traffic Challan Settlement & Legal Aid</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <style>
        /* Glassmorphism Modal & Blur Effect */
        .modal-blur-bg {
            background: rgba(15, 23, 42, 0.7);
            backdrop-filter: blur(12px);
            -webkit-backdrop-filter: blur(12px);
        }
    </style>
</head>
<body class="bg-slate-950 text-slate-100 min-h-screen font-sans selection:bg-indigo-500 selection:text-white relative">

    <!-- Top Navigation Bar -->
    <header class="border-b border-slate-800 bg-slate-900/50 sticky top-0 z-40 backdrop-blur-md">
        <div class="max-w-7xl mx-auto px-4 py-4 flex justify-between items-center">
            <div class="flex items-center space-x-3">
                <span class="text-2xl font-black tracking-tight text-transparent bg-clip-text bg-gradient-to-r from-indigo-400 to-purple-400">NyayaChallan</span>
                <span class="text-xs px-2 py-0.5 rounded bg-indigo-500/20 text-indigo-300 border border-indigo-500/30 font-medium">MVP</span>
            </div>
            <div class="flex items-center space-x-4">
                <div id="user-info" class="hidden text-sm text-slate-300">
                    <span id="display-name" class="font-semibold text-white"></span> (<span id="display-role" class="text-indigo-400"></span>)
                    <button onclick="logout()" class="ml-3 text-xs bg-rose-500/20 hover:bg-rose-500/30 text-rose-300 border border-rose-500/30 px-3 py-1.5 rounded-lg transition">Logout</button>
                </div>
                <div id="auth-buttons">
                    <button onclick="openAuthModal()" class="bg-indigo-600 hover:bg-indigo-500 text-white text-sm font-semibold px-4 py-2 rounded-xl transition shadow-lg shadow-indigo-600/30">
                        Login / Sign Up
                    </button>
                </div>
            </div>
        </div>
    </header>

    <!-- Main Content Area -->
    <main class="max-w-7xl mx-auto px-4 py-12">
        <div class="text-center max-w-3xl mx-auto mb-16">
            <h1 class="text-4xl sm:text-5xl font-extrabold tracking-tight mb-4">
                Settle Traffic Challans & Get Legal Assistance Instantly
            </h1>
            <p class="text-slate-400 text-lg">
                Upload your challan, check automated fee calculations, track court updates, and connect with verified advocates seamlessly.
            </p>
        </div>

        <!-- Quick Demo Submission / Dashboard Cards -->
        <div class="grid grid-cols-1 md:grid-cols-2 gap-8 max-w-4xl mx-auto">
            <div class="bg-slate-900/60 border border-slate-800 p-6 rounded-2xl shadow-xl">
                <h3 class="text-xl font-bold mb-2 text-indigo-300">Submit a New Challan</h3>
                <p class="text-slate-400 text-sm mb-4">Upload your e-challan slip, verify details, and track compounding status with ease.</p>
                <a href="#submit-section" class="inline-block bg-indigo-600/20 hover:bg-indigo-600/30 text-indigo-300 border border-indigo-500/30 font-semibold px-4 py-2 rounded-xl text-sm transition">Get Started &rarr;</a>
            </div>
            <div class="bg-slate-900/60 border border-slate-800 p-6 rounded-2xl shadow-xl">
                <h3 class="text-xl font-bold mb-2 text-purple-300">Track Case Status</h3>
                <p class="text-slate-400 text-sm mb-4">Enter your tracking code (e.g. CHL-1001) to view real-time court and advocate updates.</p>
                <a href="#track-section" class="inline-block bg-purple-600/20 hover:bg-purple-600/30 text-purple-300 border border-purple-500/30 font-semibold px-4 py-2 rounded-xl text-sm transition">Track Now &rarr;</a>
            </div>
        </div>
    </main>

    <!-- AUTHENTICATION MODAL (BLUR BACKGROUND OVERLAY) -->
    <div id="auth-modal" class="fixed inset-0 z-50 flex items-center justify-center p-4 modal-blur-bg hidden">
        <div class="bg-slate-900 border border-slate-800 p-8 rounded-2xl shadow-2xl w-full max-w-md text-slate-100 relative transform transition-all scale-95 opacity-0 duration-300" id="modal-container">
            
            <!-- Close Button -->
            <button onclick="closeAuthModal()" class="absolute top-4 right-4 text-slate-400 hover:text-white text-2xl font-bold focus:outline-none">&times;</button>

            <div class="text-center mb-6">
                <h2 id="modal-title" class="text-2xl font-black text-transparent bg-clip-text bg-gradient-to-r from-indigo-400 to-purple-400">Welcome to NyayaChallan</h2>
                <p id="modal-subtitle" class="text-xs text-slate-400 mt-1">Sign in to your secure dashboard</p>
            </div>

            <!-- Notification Message Box -->
            <div id="auth-msg" class="hidden mb-4 p-3 rounded-xl text-xs text-center font-medium"></div>

            <form id="modal-form" class="space-y-4">
                <div id="modal-name-group" class="hidden">
                    <label class="block text-xs font-semibold uppercase tracking-wider text-slate-300 mb-1">Full Name</label>
                    <input type="text" id="m-name" placeholder="Rishabh Choudhary" class="w-full px-4 py-2.5 bg-slate-950 rounded-xl border border-slate-800 focus:outline-none focus:border-indigo-500 text-sm">
                </div>

                <div>
                    <label class="block text-xs font-semibold uppercase tracking-wider text-slate-300 mb-1">Email Address</label>
                    <input type="email" id="m-email" required placeholder="name@example.com" class="w-full px-4 py-2.5 bg-slate-950 rounded-xl border border-slate-800 focus:outline-none focus:border-indigo-500 text-sm">
                </div>

                <div>
                    <label class="block text-xs font-semibold uppercase tracking-wider text-slate-300 mb-1">Password</label>
                    <input type="password" id="m-password" required placeholder="••••••••" class="w-full px-4 py-2.5 bg-slate-950 rounded-xl border border-slate-800 focus:outline-none focus:border-indigo-500 text-sm">
                </div>

                <div>
                    <label class="block text-xs font-semibold uppercase tracking-wider text-slate-300 mb-1">Account Type</label>
                    <select id="m-role" onchange="checkModalRole()" class="w-full px-4 py-2.5 bg-slate-950 rounded-xl border border-slate-800 focus:outline-none focus:border-indigo-500 text-sm">
                        <option value="user">Citizen / Vehicle Owner</option>
                        <option value="advocate">Advocate / Legal Counsel</option>
                    </select>
                </div>

                <div id="modal-bar-group" class="hidden">
                    <label class="block text-xs font-semibold uppercase tracking-wider text-indigo-300 mb-1">Bar Council ID</label>
                    <input type="text" id="m-bar" placeholder="e.g. UP/1234/2024" class="w-full px-4 py-2.5 bg-slate-950 rounded-xl border border-indigo-500/40 focus:outline-none focus:border-indigo-400 text-sm">
                </div>

                <button type="submit" id="modal-submit-btn" class="w-full bg-indigo-600 hover:bg-indigo-500 font-semibold py-2.5 rounded-xl transition shadow-lg shadow-indigo-600/30 text-sm mt-2">
                    Sign In
                </button>
            </form>

            <div class="mt-6 text-center text-xs text-slate-400">
                <span id="modal-toggle-txt">New to NyayaChallan?</span>
                <button onclick="toggleAuthMode()" class="text-indigo-400 hover:text-indigo-300 font-semibold ml-1 underline focus:outline-none">Create an account</button>
            </div>
        </div>
    </div>

    <!-- JavaScript Handling Modal & State -->
    <script>
        let isSignupMode = false;

        function openAuthModal() {
            const modal = document.getElementById('auth-modal');
            const container = document.getElementById('modal-container');
            modal.classList.remove('hidden');
            setTimeout(() => {
                container.classList.remove('scale-95', 'opacity-0');
                container.classList.add('scale-100', 'opacity-100');
            }, 10);
        }

        function closeAuthModal() {
            const modal = document.getElementById('auth-modal');
            const container = document.getElementById('modal-container');
            container.classList.remove('scale-100', 'opacity-100');
            container.classList.add('scale-95', 'opacity-0');
            setTimeout(() => {
                modal.classList.add('hidden');
            }, 200);
        }

        function checkModalRole() {
            const role = document.getElementById('m-role').value;
            const barGroup = document.getElementById('modal-bar-group');
            if (isSignupMode && role === 'advocate') {
                barGroup.classList.remove('hidden');
            } else {
                barGroup.classList.add('hidden');
            }
        }

        function toggleAuthMode() {
            isSignupMode = !isSignupMode;
            const title = document.getElementById('modal-title');
            const subtitle = document.getElementById('modal-subtitle');
            const nameGroup = document.getElementById('modal-name-group');
            const submitBtn = document.getElementById('modal-submit-btn');
            const toggleTxt = document.getElementById('modal-toggle-txt');
            const toggleBtn = document.querySelector('button[onclick="toggleAuthMode()"]');

            if (isSignupMode) {
                title.innerText = "Create Account";
                subtitle.innerText = "Register for instant challan tracking & legal aid";
                nameGroup.classList.remove('hidden');
                submitBtn.innerText = "Sign Up";
                toggleTxt.innerText = "Already have an account?";
                toggleBtn.innerText = "Sign In";
            } else {
                title.innerText = "Welcome to NyayaChallan";
                subtitle.innerText = "Sign in to your secure dashboard";
                nameGroup.classList.add('hidden');
                document.getElementById('modal-bar-group').classList.add('hidden');
                submitBtn.innerText = "Sign In";
                toggleTxt.innerText = "New to NyayaChallan?";
                toggleBtn.innerText = "Create an account";
            }
            checkModalRole();
        }

        // Check Login State on Load
        window.addEventListener('DOMContentLoaded', () => {
            const token = localStorage.getItem('nyaya_token');
            const name = localStorage.getItem('nyaya_name');
            const role = localStorage.getItem('nyaya_role');

            if (token && name) {
                document.getElementById('auth-buttons').classList.add('hidden');
                document.getElementById('user-info').classList.remove('hidden');
                document.getElementById('display-name').innerText = name;
                document.getElementById('display-role').innerText = role === 'advocate' ? 'Advocate' : 'Citizen';
            }
        });

        function logout() {
            localStorage.clear();
            window.location.reload();
        }

        // Handle Form Submission via AJAX
        document.getElementById('modal-form').addEventListener('submit', async function(e) {
            e.preventDefault();
            const email = document.getElementById('m-email').value;
            const password = document.getElementById('m-password').value;
            const role = document.getElementById('m-role').value;
            const name = document.getElementById('m-name').value;
            const bar_council_id = document.getElementById('m-bar').value;
            const msgBox = document.getElementById('auth-msg');

            msgBox.classList.add('hidden');

            const endpoint = isSignupMode ? '/api/signup' : '/api/login';
            const payload = isSignupMode ? { name, email, password, role, bar_council_id } : { email, password };

            try {
                const response = await fetch(endpoint, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                });

                const data = await response.json();

                if (!response.ok) {
                    throw new Error(data.detail || "Authentication failed!");
                }

                msgBox.className = "mb-4 p-3 rounded-xl text-xs text-center font-medium bg-emerald-500/20 text-emerald-300 border border-emerald-500/30";
                msgBox.innerText = data.message;
                msgBox.classList.remove('hidden');

                if (!isSignupMode) {
                    localStorage.setItem('nyaya_token', data.token);
                    localStorage.setItem('nyaya_role', data.role);
                    localStorage.setItem('nyaya_name', data.name);

                    setTimeout(() => {
                        window.location.reload();
                    }, 800);
                } else {
                    setTimeout(() => { toggleAuthMode(); }, 1200);
                }

            } catch (err) {
                msgBox.className = "mb-4 p-3 rounded-xl text-xs text-center font-medium bg-rose-500/20 text-rose-300 border border-rose-500/30";
                msgBox.innerText = err.message;
                msgBox.classList.remove('hidden');
            }
        });
    </script>
</body>
</html>