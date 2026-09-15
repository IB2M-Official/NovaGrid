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
            serverUrl = "http://10.0.2.2:8000", // Default Android emulator loopback host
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
        !isEnabled -> "Idle (Disabled)"
        !isWifi -> "Hardware conditions not met (Wi-Fi disconnected)"
        !isPowerOk -> "Hardware conditions not met (requires Wi-Fi and charging or >70% battery)"
        else -> "Computing task #$taskCount (Ready for execution)"
    }

    // Simulated background execution telemetry loop
    LaunchedEffect(isEnabled, isWifi, isPowerOk) {
        if (isEnabled && isWifi && isPowerOk) {
            while (true) {
                delay(8000)
                taskCount++
                bandwidthBytes += (45 * 1024)
                logs.add(0, "[${java.time.LocalTime.now()}] Task #$taskCount processed successfully.")
            }
        }
    }

    Column(modifier = Modifier.padding(16.dp)) {
        Text("NovaGrid Compute Node", fontSize = 22.sp, color = Color.White)
        Text("Decentralized opportunistic compute network", fontSize = 14.sp, color = Color.Gray)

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
                Text("Contribute idle compute power", color = Color.White)
                Text("Only executes while charging or battery >= 70% on Wi-Fi", fontSize = 12.sp, color = Color.LightGray)
            }
            Switch(
                checked = isEnabled,
                onCheckedChange = { isEnabled = it }
            )
        }

        Spacer(modifier = Modifier.height(16.dp))

        // Metrics Dashboard Card
        Card(
            modifier = Modifier.fillMaxWidth(),
            colors = CardDefaults.cardColors(containerColor = Color(0xFF252525))
        ) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text(
                    text = "Status: $currentStatus",
                    color = if (currentStatus.startsWith("Computing")) Color.Green else Color.Yellow
                )
                Spacer(modifier = Modifier.height(8.dp))
                Text("Wi-Fi Connected: ${if (isWifi) "YES" else "NO"}", color = Color.White)
                Text("Power Status: ${if (isPowerOk) "SUFFICIENT" else "INSUFFICIENT"}", color = Color.White)
                Text("Tasks Processed: $taskCount", color = Color.White)
                Text("Bandwidth Consumed: ${bandwidthBytes / 1024} KB", color = Color.White)
            }
        }

        Spacer(modifier = Modifier.height(16.dp))
        Text("Real-Time Activity Log:", color = Color.White, fontSize = 16.sp)
        Spacer(modifier = Modifier.height(8.dp))

        // Scrolling Activity Console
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
