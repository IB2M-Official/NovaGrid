package com.novagrid.demo

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.novagrid.sdk.HardwareGuard
import com.novagrid.sdk.NovaGrid
import kotlinx.coroutines.delay

class MainActivity : ComponentActivity() {

    private lateinit var hardwareGuard: HardwareGuard

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        // Initialize NovaGrid SDK
        NovaGrid.initialize(
            context = applicationContext,
            serverUrl = "http://10.0.2.2:8000", // Standard Android Emulator loopback
            apiKey = "demo_developer_key"
        )

        hardwareGuard = HardwareGuard(applicationContext)
        hardwareGuard.startListening()

        setContent {
            MaterialTheme {
                Surface(modifier = Modifier.fillMaxSize(), color = Color(0xFF121212)) {
                    NovaGridDashboard(hardwareGuard)
                }
            }
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        hardwareGuard.stopListening()
    }
}

@Composable
fun NovaGridDashboard(guard: HardwareGuard) {
    var isEnabled by remember { mutableStateOf(false) }
    var taskCount by remember { mutableStateOf(0) }
    var bandwidthBytes by remember { mutableStateOf(1024L * 245) }
    val logs = remember { mutableStateListOf<String>() }

    val isWifi by guard.isWifiAvailable.collectAsState()
    val isPowerOk by guard.isPowerSufficient.collectAsState()

    val currentStatus = when {
        !isEnabled -> "En veille (Désactivé)"
        !isWifi -> "Conditions non remplies (Wi-Fi manquant)"
        !isPowerOk -> "Conditions non remplies (Batterie < 70% et hors charge)"
        else -> "En calcul (Prêt pour exécution)"
    }

    // Simulated log polling loop
    LaunchedEffect(isEnabled, isWifi, isPowerOk) {
        if (isEnabled && isWifi && isPowerOk) {
            while (true) {
                delay(8000)
                taskCount++
                bandwidthBytes += (45 * 1024)
                logs.add(0, "[${java.time.LocalTime.now()}] Tâche #$taskCount complétée avec succès.")
            }
        }
    }

    Column(modifier = Modifier.padding(16.dp)) {
        Text("NovaGrid Compute Node", fontSize = 22.sp, color = Color.White)
        Text("Réseau DePIN sur smartphone inactif", fontSize = 14.sp, color = Color.Gray)

        Spacer(modifier = Modifier.height(16.dp))

        // Activation Switch
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .background(Color(0xFF1E1E1E))
                .padding(16.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Column {
                Text("Partager ma puissance inactive", color = Color.White)
                Text("Seulement en charge ou batterie >= 70% sur Wi-Fi", fontSize = 12.sp, color = Color.LightGray)
            }
            Switch(
                checked = isEnabled,
                onCheckedChange = { isEnabled = it }
            )
        }

        Spacer(modifier = Modifier.height(16.dp))

        // Metrics Dashboard
        Card(
            modifier = Modifier.fillMaxWidth(),
            colors = CardDefaults.cardColors(containerColor = Color(0xFF252525))
        ) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text("Statut : $currentStatus", color = if (currentStatus.startsWith("En calcul")) Color.Green else Color.Yellow)
                Spacer(modifier = Modifier.height(8.dp))
                Text("Wi-Fi actif : ${if (isWifi) "OUI" else "NON"}", color = Color.White)
                Text("Condition d'alimentation : ${if (isPowerOk) "OK" else "INSUFFISANTE"}", color = Color.White)
                Text("Tâches traitées : $taskCount", color = Color.White)
                Text("Bande passante consommée : ${bandwidthBytes / 1024} Ko", color = Color.White)
            }
        }

        Spacer(modifier = Modifier.height(16.dp))
        Text("Journal d'activité en direct :", color = Color.White, fontSize = 16.sp)
        Spacer(modifier = Modifier.height(8.dp))

        // Scrolling Console Log
        LazyColumn(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f)
                .background(Color.Black)
                .padding(8.dp)
        ) {
            items(logs) { log ->
                Text(log, color = Color(0xFF00FF66), fontSize = 12.sp, fontFamily = FontFamily.Monospace)
            }
        }
    }
}
